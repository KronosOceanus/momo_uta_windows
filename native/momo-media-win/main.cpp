#define NOMINMAX
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <fcntl.h>
#include <io.h>
#include <mfapi.h>
#include <mferror.h>
#include <mfidl.h>
#include <mfreadwrite.h>
#include <propvarutil.h>
#include <wrl/client.h>
#include <miniaudio.h>
#include <nlohmann/json.hpp>
#include "../common/flac_streaminfo.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cwctype>
#include <cstring>
#include <filesystem>
#include <iterator>
#include <limits>
#include <memory>
#include <string>
#include <vector>

#pragma comment(lib, "mfplat.lib")
#pragma comment(lib, "mfreadwrite.lib")
#pragma comment(lib, "mfuuid.lib")
#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "propsys.lib")

namespace {
using Microsoft::WRL::ComPtr;
using Json = nlohmann::json;
constexpr DWORD kFirstAudioStream = static_cast<DWORD>(MF_SOURCE_READER_FIRST_AUDIO_STREAM);
constexpr DWORD kAllStreams = static_cast<DWORD>(MF_SOURCE_READER_ALL_STREAMS);
constexpr DWORD kMediaSource = static_cast<DWORD>(MF_SOURCE_READER_MEDIASOURCE);

enum class ErrorCode {
    input_missing, unsupported_format, no_audio_track, decode_failed,
    permission_denied, disk_full, output_failed, invalid_args, cancelled,
    consumer_closed, timeout
};

const char* error_name(ErrorCode code) {
    switch (code) {
    case ErrorCode::input_missing: return "input_missing";
    case ErrorCode::unsupported_format: return "unsupported_format";
    case ErrorCode::no_audio_track: return "no_audio_track";
    case ErrorCode::decode_failed: return "decode_failed";
    case ErrorCode::permission_denied: return "permission_denied";
    case ErrorCode::disk_full: return "disk_full";
    case ErrorCode::output_failed: return "output_failed";
    case ErrorCode::invalid_args: return "invalid_args";
    case ErrorCode::cancelled: return "cancelled";
    case ErrorCode::consumer_closed: return "consumer_closed";
    case ErrorCode::timeout: return "timeout";
    }
    return "decode_failed";
}

struct Failure final { ErrorCode code; HRESULT hr = S_OK; };

void write_handle(HANDLE handle, const void* data, size_t bytes, ErrorCode fallback) {
    const auto* cursor = static_cast<const BYTE*>(data);
    while (bytes) {
        const DWORD request = static_cast<DWORD>(std::min<size_t>(bytes, 1u << 20));
        DWORD written = 0;
        if (!WriteFile(handle, cursor, request, &written, nullptr) || written == 0) {
            const DWORD error = GetLastError();
            if (handle == GetStdHandle(STD_OUTPUT_HANDLE) &&
                (error == ERROR_BROKEN_PIPE || error == ERROR_NO_DATA))
                throw Failure{ErrorCode::consumer_closed, HRESULT_FROM_WIN32(error)};
            if (error == ERROR_DISK_FULL || error == ERROR_HANDLE_DISK_FULL)
                throw Failure{ErrorCode::disk_full, HRESULT_FROM_WIN32(error)};
            throw Failure{fallback, HRESULT_FROM_WIN32(error)};
        }
        cursor += written;
        bytes -= written;
    }
}

std::string hr_diagnostic(HRESULT hr) {
    if (hr == S_OK) return {};
    char text[32]{};
    std::snprintf(text, sizeof(text), "HRESULT:0x%08lx", static_cast<unsigned long>(hr));
    return text;
}

void report_failure(const Failure& failure) noexcept {
    try {
        Json line = {{"error", error_name(failure.code)}, {"message", error_name(failure.code)}};
        const auto diagnostic = hr_diagnostic(failure.hr);
        if (!diagnostic.empty()) line["diagnostic"] = diagnostic;
        const std::string output = line.dump() + "\n";
        const HANDLE err = GetStdHandle(STD_ERROR_HANDLE);
        if (err != nullptr && err != INVALID_HANDLE_VALUE) {
            DWORD written = 0;
            WriteFile(err, output.data(), static_cast<DWORD>(output.size()), &written, nullptr);
        }
    } catch (...) {}
}

struct Options {
    std::wstring mode;
    std::filesystem::path input;
    std::filesystem::path output;
    unsigned rate = 44100;
    unsigned channels = 2;
    unsigned bits = 16;
    bool has_output = false;
};

unsigned parse_uint(const std::wstring& value, unsigned minimum, unsigned maximum) {
    if (value.empty()) throw Failure{ErrorCode::invalid_args};
    unsigned result = 0;
    for (wchar_t c : value) {
        if (c < L'0' || c > L'9') throw Failure{ErrorCode::invalid_args};
        const unsigned digit = static_cast<unsigned>(c - L'0');
        if (digit > maximum || result > (maximum - digit) / 10) throw Failure{ErrorCode::invalid_args};
        result = result * 10 + digit;
    }
    if (result < minimum || result > maximum) throw Failure{ErrorCode::invalid_args};
    return result;
}

Options parse_options(int argc, wchar_t** argv) {
    if (argc < 2) throw Failure{ErrorCode::invalid_args};
    Options options;
    options.mode = argv[1];
    for (int i = 2; i < argc; ++i) {
        const std::wstring key = argv[i];
        if (i + 1 >= argc) throw Failure{ErrorCode::invalid_args};
        const std::wstring value = argv[++i];
        if (key == L"--input") options.input = value;
        else if (key == L"--output") { options.output = value; options.has_output = true; }
        else if (key == L"--rate") options.rate = parse_uint(value, 8000, 192000);
        else if (key == L"--channels") options.channels = parse_uint(value, 1, 2);
        else if (key == L"--bits") options.bits = parse_uint(value, 16, 16);
        else if (key == L"--format" && value == L"s16le") options.bits = 16;
        else throw Failure{ErrorCode::invalid_args};
    }
    if (options.input.empty()) throw Failure{ErrorCode::invalid_args};
    if ((options.mode == L"pcm" && (options.has_output || options.bits != 16)) ||
        (options.mode == L"wav" && (!options.has_output || options.bits != 16)) ||
        (options.mode != L"pcm" && options.mode != L"wav" && options.mode != L"probe"))
        throw Failure{ErrorCode::invalid_args};
    return options;
}

struct MfSession {
    MfSession() {
        const HRESULT co = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
        if (FAILED(co) && co != RPC_E_CHANGED_MODE) throw Failure{ErrorCode::decode_failed, co};
        uninitialize_com = SUCCEEDED(co);
        const HRESULT hr = MFStartup(MF_VERSION, MFSTARTUP_FULL);
        if (FAILED(hr)) {
            if (uninitialize_com) CoUninitialize();
            uninitialize_com = false;
            throw Failure{ErrorCode::decode_failed, hr};
        }
        started = true;
    }
    ~MfSession() { if (started) MFShutdown(); if (uninitialize_com) CoUninitialize(); }
    bool started = false;
    bool uninitialize_com = false;
};

struct AudioInfo { unsigned rate = 0; unsigned channels = 0; double duration = 0.0; };

class Source {
public:
    explicit Source(const std::filesystem::path& path) {
        auto extension = path.extension().wstring();
        std::transform(extension.begin(), extension.end(), extension.begin(),
                       [](wchar_t ch) { return static_cast<wchar_t>(std::towlower(ch)); });
        is_flac_ = extension == L".flac";
        const DWORD attributes = GetFileAttributesW(path.c_str());
        if (attributes == INVALID_FILE_ATTRIBUTES) {
            const DWORD error = GetLastError();
            throw Failure{error == ERROR_ACCESS_DENIED ? ErrorCode::permission_denied
                                                       : ErrorCode::input_missing,
                          HRESULT_FROM_WIN32(error)};
        }
        if (attributes & FILE_ATTRIBUTE_DIRECTORY)
            throw Failure{ErrorCode::input_missing};
        ComPtr<IMFAttributes> attrs;
        HRESULT hr = MFCreateAttributes(&attrs, 2);
        if (FAILED(hr)) throw Failure{ErrorCode::decode_failed, hr};
        hr = attrs->SetUINT32(MF_READWRITE_DISABLE_CONVERTERS, FALSE);
        if (FAILED(hr)) throw Failure{ErrorCode::decode_failed, hr};
        hr = MFCreateSourceReaderFromURL(path.c_str(), attrs.Get(), &reader_);
        if (FAILED(hr)) throw Failure{classify(hr), hr};
        select_audio_track();
        inspect_native_type();
    }

    const AudioInfo& info() const { return info_; }
    bool is_flac() const { return is_flac_; }

    double measure_duration() {
        std::vector<int16_t> pcm;
        bool end = false;
        uint64_t frames = 0;
        while (!end) {
            if (read(pcm, end)) {
                const uint64_t chunk_frames = pcm.size() / info_.channels;
                if (chunk_frames > std::numeric_limits<uint64_t>::max() - frames)
                    throw Failure{ErrorCode::decode_failed};
                frames += chunk_frames;
            }
        }
        if (frames == 0 || info_.rate == 0) throw Failure{ErrorCode::decode_failed};
        return static_cast<double>(frames) / info_.rate;
    }

    void request_pcm() {
        ComPtr<IMFMediaType> output;
        HRESULT hr = MFCreateMediaType(&output);
        if (FAILED(hr)) throw Failure{ErrorCode::decode_failed, hr};
        auto check = [](HRESULT value) {
            if (FAILED(value)) throw Failure{classify(value), value};
        };
        check(output->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Audio));
        check(output->SetGUID(MF_MT_SUBTYPE, MFAudioFormat_PCM));
        check(output->SetUINT32(MF_MT_AUDIO_BITS_PER_SAMPLE, 16));
        check(output->SetUINT32(MF_MT_AUDIO_SAMPLES_PER_SECOND, info_.rate));
        check(output->SetUINT32(MF_MT_AUDIO_NUM_CHANNELS, info_.channels));
        check(output->SetUINT32(MF_MT_AUDIO_BLOCK_ALIGNMENT, info_.channels * 2));
        check(output->SetUINT32(MF_MT_AUDIO_AVG_BYTES_PER_SECOND, info_.rate * info_.channels * 2));
        check(output->SetUINT32(MF_MT_ALL_SAMPLES_INDEPENDENT, TRUE));
        ComPtr<IMFMediaType> native;
        if (SUCCEEDED(reader_->GetNativeMediaType(kFirstAudioStream, 0, &native))) {
            UINT32 mask = 0;
            if (SUCCEEDED(native->GetUINT32(MF_MT_AUDIO_CHANNEL_MASK, &mask)) && mask)
                output->SetUINT32(MF_MT_AUDIO_CHANNEL_MASK, mask);
        }
        hr = reader_->SetCurrentMediaType(kFirstAudioStream, nullptr, output.Get());
        if (FAILED(hr)) throw Failure{classify(hr), hr};
    }

    bool read(std::vector<int16_t>& pcm, bool& end) {
        DWORD actual_stream = 0, flags = 0;
        LONGLONG timestamp = 0;
        ComPtr<IMFSample> sample;
        const HRESULT hr = reader_->ReadSample(kFirstAudioStream, 0,
                                                &actual_stream, &flags, &timestamp, &sample);
        if (FAILED(hr)) throw Failure{classify(hr), hr};
        if (flags & MF_SOURCE_READERF_ERROR) throw Failure{ErrorCode::decode_failed};
        if (flags & MF_SOURCE_READERF_ENDOFSTREAM) end = true;
        if (!sample) return false;
        ComPtr<IMFMediaBuffer> buffer;
        HRESULT result = sample->ConvertToContiguousBuffer(&buffer);
        if (FAILED(result)) throw Failure{ErrorCode::decode_failed, result};
        BYTE* bytes = nullptr;
        DWORD max_length = 0, current_length = 0;
        result = buffer->Lock(&bytes, &max_length, &current_length);
        if (FAILED(result)) throw Failure{ErrorCode::decode_failed, result};
        const size_t frame_bytes = static_cast<size_t>(info_.channels) * sizeof(int16_t);
        if (current_length == 0 || current_length % frame_bytes != 0) {
            buffer->Unlock();
            throw Failure{ErrorCode::decode_failed};
        }
        pcm.resize(current_length / sizeof(int16_t));
        std::memcpy(pcm.data(), bytes, current_length);
        buffer->Unlock();
        return true;
    }

private:
    static ErrorCode classify(HRESULT hr) {
        if (hr == MF_E_TOPO_CODEC_NOT_FOUND) return ErrorCode::unsupported_format;
        if (hr == E_ACCESSDENIED || hr == HRESULT_FROM_WIN32(ERROR_ACCESS_DENIED))
            return ErrorCode::permission_denied;
        return ErrorCode::decode_failed;
    }

    void select_audio_track() {
        HRESULT hr = reader_->SetStreamSelection(kAllStreams, FALSE);
        if (FAILED(hr)) throw Failure{ErrorCode::decode_failed, hr};
        ComPtr<IMFMediaType> type;
        hr = reader_->GetNativeMediaType(kFirstAudioStream, 0, &type);
        if (hr == MF_E_INVALIDSTREAMNUMBER || hr == MF_E_NO_MORE_TYPES)
            throw Failure{ErrorCode::no_audio_track, hr};
        if (FAILED(hr)) throw Failure{classify(hr), hr};
        hr = reader_->SetStreamSelection(kFirstAudioStream, TRUE);
        if (FAILED(hr)) throw Failure{ErrorCode::no_audio_track, hr};
    }

    void inspect_native_type() {
        ComPtr<IMFMediaType> type;
        HRESULT hr = reader_->GetCurrentMediaType(kFirstAudioStream, &type);
        if (FAILED(hr)) hr = reader_->GetNativeMediaType(kFirstAudioStream, 0, &type);
        if (FAILED(hr)) throw Failure{classify(hr), hr};
        UINT32 rate = 0, channels = 0;
        if (FAILED(type->GetUINT32(MF_MT_AUDIO_SAMPLES_PER_SECOND, &rate)) ||
            FAILED(type->GetUINT32(MF_MT_AUDIO_NUM_CHANNELS, &channels)) || rate == 0 || channels == 0 || channels > 32)
            throw Failure{ErrorCode::decode_failed};
        info_.rate = rate;
        info_.channels = channels;
        PROPVARIANT duration;
        PropVariantInit(&duration);
        hr = reader_->GetPresentationAttribute(kMediaSource, MF_PD_DURATION, &duration);
        if (SUCCEEDED(hr) && duration.vt == VT_UI8)
            info_.duration = static_cast<double>(duration.uhVal.QuadPart) / 10'000'000.0;
        PropVariantClear(&duration);
    }

    ComPtr<IMFSourceReader> reader_;
    AudioInfo info_;
    bool is_flac_ = false;
};

class AtomicWav {
public:
    explicit AtomicWav(const std::filesystem::path& output) : target_(output) {
        std::error_code ec;
        if (!std::filesystem::is_directory(target_.parent_path(), ec) || std::filesystem::exists(target_, ec))
            throw Failure{ErrorCode::output_failed};
        GUID id{};
        if (FAILED(CoCreateGuid(&id))) throw Failure{ErrorCode::output_failed};
        wchar_t suffix[48]{};
        StringFromGUID2(id, suffix, static_cast<int>(std::size(suffix)));
        temp_ = target_.parent_path() / (L"." + target_.filename().wstring() + L".tmp" + suffix);
        handle_ = CreateFileW(temp_.c_str(), GENERIC_WRITE | GENERIC_READ, 0, nullptr, CREATE_NEW,
                              FILE_ATTRIBUTE_TEMPORARY, nullptr);
        if (handle_ == INVALID_HANDLE_VALUE)
            throw Failure{ErrorCode::output_failed, HRESULT_FROM_WIN32(GetLastError())};
        const BYTE blank[44]{};
        write_handle(handle_, blank, sizeof(blank), ErrorCode::output_failed);
    }
    ~AtomicWav() {
        if (handle_ != INVALID_HANDLE_VALUE) CloseHandle(handle_);
        if (!published_ && !temp_.empty()) DeleteFileW(temp_.c_str());
    }
    void write(const void* data, size_t size) {
        if (size > std::numeric_limits<uint32_t>::max() - data_bytes_) throw Failure{ErrorCode::output_failed};
        write_handle(handle_, data, size, ErrorCode::disk_full);
        data_bytes_ += static_cast<uint32_t>(size);
    }
    void finish(unsigned rate, unsigned channels) {
        BYTE header[44]{};
        auto put16 = [&](size_t offset, uint16_t value) {
            header[offset] = static_cast<BYTE>(value); header[offset + 1] = static_cast<BYTE>(value >> 8);
        };
        auto put32 = [&](size_t offset, uint32_t value) {
            for (unsigned i = 0; i < 4; ++i) header[offset + i] = static_cast<BYTE>(value >> (8 * i));
        };
        std::memcpy(header, "RIFF", 4); put32(4, data_bytes_ + 36);
        std::memcpy(header + 8, "WAVEfmt ", 8); put32(16, 16); put16(20, 1);
        put16(22, static_cast<uint16_t>(channels)); put32(24, rate);
        put32(28, rate * channels * 2); put16(32, static_cast<uint16_t>(channels * 2));
        put16(34, 16); std::memcpy(header + 36, "data", 4); put32(40, data_bytes_);
        LARGE_INTEGER zero{};
        if (!SetFilePointerEx(handle_, zero, nullptr, FILE_BEGIN)) throw Failure{ErrorCode::output_failed};
        write_handle(handle_, header, sizeof(header), ErrorCode::output_failed);
        if (!FlushFileBuffers(handle_)) throw Failure{ErrorCode::output_failed, HRESULT_FROM_WIN32(GetLastError())};
        CloseHandle(handle_); handle_ = INVALID_HANDLE_VALUE;
        if (!MoveFileExW(temp_.c_str(), target_.c_str(), MOVEFILE_WRITE_THROUGH))
            throw Failure{ErrorCode::output_failed, HRESULT_FROM_WIN32(GetLastError())};
        published_ = true;
    }
private:
    std::filesystem::path target_, temp_;
    HANDLE handle_ = INVALID_HANDLE_VALUE;
    uint32_t data_bytes_ = 0;
    bool published_ = false;
};

class Output {
public:
    explicit Output(const Options& options) : options_(options) {
        if (options_.mode == L"wav") wav_ = std::make_unique<AtomicWav>(options_.output);
        else if (options_.mode == L"pcm") {
            _setmode(_fileno(stdout), _O_BINARY);
            handle_ = GetStdHandle(STD_OUTPUT_HANDLE);
            if (!handle_ || handle_ == INVALID_HANDLE_VALUE) throw Failure{ErrorCode::output_failed};
        }
    }
    void write(const int16_t* samples, size_t frames) {
        const size_t bytes = frames * options_.channels * sizeof(int16_t);
        if (wav_) wav_->write(samples, bytes);
        else if (handle_) write_handle(handle_, samples, bytes, ErrorCode::output_failed);
    }
    void finish() { if (wav_) wav_->finish(options_.rate, options_.channels); }
private:
    const Options& options_;
    std::unique_ptr<AtomicWav> wav_;
    HANDLE handle_ = nullptr;
};

void run_probe(const Options& options) {
    MfSession session;
    Source source(options.input);
    source.request_pcm();
    const auto& info = source.info();
    double duration = info.duration;
    if (source.is_flac()) {
        const auto stream_info = flac_streaminfo::read(options.input);
        duration = stream_info
            ? static_cast<double>(stream_info->total_samples) / stream_info->sample_rate
            : source.measure_duration();
    }
    if (!std::isfinite(duration) || duration <= 0 || info.rate == 0 || info.channels == 0)
        throw Failure{ErrorCode::decode_failed};
    const std::string line = Json{{"duration", duration}, {"sampleRate", info.rate},
                                  {"channels", info.channels}}.dump() + "\n";
    write_handle(GetStdHandle(STD_OUTPUT_HANDLE), line.data(), line.size(), ErrorCode::output_failed);
}

void run_decode(const Options& options) {
    MfSession session;
    Source source(options.input);
    source.request_pcm();
    ma_data_converter_config config = ma_data_converter_config_init(
        ma_format_s16, ma_format_s16, source.info().channels, options.channels,
        source.info().rate, options.rate);
    config.resampling.algorithm = ma_resample_algorithm_linear;
    config.resampling.linear.lpfOrder = 4; // miniaudio's documented default anti-alias filter order.
    ma_data_converter converter{};
    if (ma_data_converter_init(&config, nullptr, &converter) != MA_SUCCESS)
        throw Failure{ErrorCode::decode_failed};
    struct ConverterGuard { ma_data_converter* value; ~ConverterGuard() { ma_data_converter_uninit(value, nullptr); } } guard{&converter};
    Output output(options);
    std::vector<int16_t> input;
    std::vector<int16_t> converted;
    bool end = false;
    uint64_t total_input_frames = 0;
    uint64_t total_output_frames = 0;
    while (!end) {
        const bool got = source.read(input, end);
        if (!got) continue;
        const uint64_t input_frames = input.size() / source.info().channels;
        uint64_t expected = 0;
        if (ma_data_converter_get_expected_output_frame_count(&converter, input_frames, &expected) != MA_SUCCESS)
            throw Failure{ErrorCode::decode_failed};
        const uint64_t capacity = expected + 4096;
        if (capacity > std::numeric_limits<size_t>::max() / options.channels)
            throw Failure{ErrorCode::decode_failed};
        converted.resize(static_cast<size_t>(capacity) * options.channels);
        ma_uint64 consumed = input_frames, produced = capacity;
        if (ma_data_converter_process_pcm_frames(&converter, input.data(), &consumed,
                                                  converted.data(), &produced) != MA_SUCCESS || consumed != input_frames)
            throw Failure{ErrorCode::decode_failed};
        total_input_frames += input_frames;
        if (produced) output.write(converted.data(), static_cast<size_t>(produced));
        total_output_frames += produced;
    }
    if (total_input_frames == 0) throw Failure{ErrorCode::decode_failed};
    uint64_t expected_total = 0;
    if (ma_data_converter_get_expected_output_frame_count(&converter, total_input_frames, &expected_total) != MA_SUCCESS)
        throw Failure{ErrorCode::decode_failed};
    std::vector<int16_t> silence(4096 * source.info().channels, 0);
    while (total_output_frames < expected_total) {
        const uint64_t need = expected_total - total_output_frames;
        const uint64_t capacity = std::min<uint64_t>(need + 4096, 65536);
        converted.resize(static_cast<size_t>(capacity) * options.channels);
        ma_uint64 consumed = 4096, produced = capacity;
        if (ma_data_converter_process_pcm_frames(&converter, silence.data(), &consumed,
                                                  converted.data(), &produced) != MA_SUCCESS || produced == 0)
            throw Failure{ErrorCode::decode_failed};
        const uint64_t keep = std::min<uint64_t>(produced, need);
        output.write(converted.data(), static_cast<size_t>(keep));
        total_output_frames += keep;
    }
    output.finish();
}

} // namespace

int wmain(int argc, wchar_t** argv) {
    try {
        const Options options = parse_options(argc, argv);
        if (options.mode == L"probe") run_probe(options);
        else run_decode(options);
        return 0;
    } catch (const Failure& failure) {
        report_failure(failure);
        return 1;
    } catch (...) {
        report_failure(Failure{ErrorCode::decode_failed});
        return 1;
    }
}
