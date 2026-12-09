#include "miniaudio.h"
#include "SoundTouch.h"
#include <nlohmann/json.hpp>

#define NOMINMAX
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <fcntl.h>
#include <io.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstdint>
#include <cstdio>
#include <cwctype>
#include <cstring>
#include <deque>
#include <future>
#include <filesystem>
#include <iostream>
#include <memory>
#include <mutex>
#include <optional>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

namespace {
using Json = nlohmann::json;
constexpr ma_uint32 kSampleRate = 48000;
constexpr ma_uint32 kChannels = 2;
constexpr std::size_t kChunkFrames = 2048;
constexpr std::size_t kRingFrames = kSampleRate * 4;
constexpr std::size_t kMaxLineBytes = 64 * 1024;

std::wstring quoteWindowsArgument(const std::wstring& argument) {
    std::wstring quoted = L"\"";
    std::size_t slashes = 0;
    for (wchar_t ch : argument) {
        if (ch == L'\\') ++slashes;
        else if (ch == L'"') {
            quoted.append(slashes * 2 + 1, L'\\');
            quoted.push_back(ch);
            slashes = 0;
        } else {
            quoted.append(slashes, L'\\');
            slashes = 0;
            quoted.push_back(ch);
        }
    }
    quoted.append(slashes * 2, L'\\');
    quoted.push_back(L'"');
    return quoted;
}

std::wstring findFfmpegPath() {
    std::array<wchar_t, 32768> module{};
    const auto length = GetModuleFileNameW(nullptr, module.data(), static_cast<DWORD>(module.size()));
    std::filesystem::path executableDir;
    if (length > 0 && length < module.size()) {
        executableDir = std::filesystem::path(std::wstring(module.data(), length)).parent_path();
        const auto bundled = executableDir.parent_path() / L"bin" / L"ffmpeg.exe";
        if (GetFileAttributesW(bundled.c_str()) != INVALID_FILE_ATTRIBUTES) return bundled.wstring();
    }
    std::array<wchar_t, 32768> located{};
    const auto found = SearchPathW(nullptr, L"ffmpeg.exe", nullptr,
                                   static_cast<DWORD>(located.size()), located.data(), nullptr);
    return found > 0 && found < located.size() ? std::wstring(located.data(), found) : std::wstring{};
}

bool runCaptured(const std::wstring& executable, std::wstring command, std::string& output,
                 DWORD timeoutMs = 1200) {
    SECURITY_ATTRIBUTES security{sizeof(security), nullptr, TRUE};
    HANDLE readPipe = nullptr, writePipe = nullptr;
    if (!CreatePipe(&readPipe, &writePipe, &security, 0)) return false;
    SetHandleInformation(readPipe, HANDLE_FLAG_INHERIT, 0);
    STARTUPINFOW startup{};
    startup.cb = sizeof(startup);
    startup.dwFlags = STARTF_USESTDHANDLES;
    startup.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
    startup.hStdOutput = GetStdHandle(STD_OUTPUT_HANDLE);
    startup.hStdError = writePipe;
    PROCESS_INFORMATION process{};
    std::vector<wchar_t> mutableCommand(command.begin(), command.end());
    mutableCommand.push_back(L'\0');
    const BOOL created = CreateProcessW(executable.c_str(), mutableCommand.data(), nullptr, nullptr, TRUE,
        CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT, nullptr, nullptr, &startup, &process);
    CloseHandle(writePipe);
    if (!created) { CloseHandle(readPipe); return false; }
    CloseHandle(process.hThread);
    const DWORD wait = WaitForSingleObject(process.hProcess, timeoutMs);
    if (wait != WAIT_OBJECT_0) {
        TerminateProcess(process.hProcess, 1);
        WaitForSingleObject(process.hProcess, 200);
        CloseHandle(process.hProcess);
        CloseHandle(readPipe);
        return false;
    }
    DWORD exitCode = 1;
    GetExitCodeProcess(process.hProcess, &exitCode);
    CloseHandle(process.hProcess);
    if (exitCode == 0) {
        std::array<char, 4096> buffer{};
        DWORD count = 0;
        while (ReadFile(readPipe, buffer.data(), static_cast<DWORD>(buffer.size()), &count, nullptr) && count) {
            output.append(buffer.data(), count);
            if (output.size() > 16384) { CloseHandle(readPipe); return false; }
        }
    }
    CloseHandle(readPipe);
    return exitCode == 0;
}

bool probeDuration(const std::wstring& ffmpeg, const std::wstring& source, ma_uint64& frames) {
    const auto command = quoteWindowsArgument(ffmpeg) +
        L" -nostdin -hide_banner -i " + quoteWindowsArgument(source) +
        L" -map 0:a:0 -frames:a 1 -f null NUL";
    std::string text;
    if (!runCaptured(ffmpeg, command, text)) return false;
    const auto marker = text.find("Duration: ");
    if (marker == std::string::npos) return false;
    int hours = 0, minutes = 0;
    double seconds = 0.0;
    if (sscanf_s(text.c_str() + marker + 10, "%d:%d:%lf", &hours, &minutes, &seconds) != 3)
        return false;
    const double duration = hours * 3600.0 + minutes * 60.0 + seconds;
    if (!std::isfinite(duration) || duration <= 0.0 || duration > 24.0 * 60.0 * 60.0) return false;
    frames = static_cast<ma_uint64>(duration * kSampleRate);
    return frames > 0;
}

class FfmpegPcmStream final {
public:
    ~FfmpegPcmStream() { stop(); }
    bool start(const std::wstring& ffmpeg, const std::wstring& source, ma_uint64 frame) {
        stop();
        carryBytes_ = 0;
        SECURITY_ATTRIBUTES security{sizeof(security), nullptr, TRUE};
        HANDLE childRead = nullptr;
        if (!CreatePipe(&childRead, &readPipe_, &security, 1024 * 1024)) return false;
        SetHandleInformation(childRead, HANDLE_FLAG_INHERIT, 0);
        const double seconds = static_cast<double>(frame) / kSampleRate;
        std::wstring command = quoteWindowsArgument(ffmpeg) + L" -nostdin -hide_banner -loglevel error -ss " +
            std::to_wstring(seconds) + L" -i " + quoteWindowsArgument(source) +
            L" -map 0:a:0 -vn -ac 2 -ar 48000 -c:a pcm_f32le -f f32le pipe:1";
        std::vector<wchar_t> mutableCommand(command.begin(), command.end());
        mutableCommand.push_back(L'\0');
        STARTUPINFOW startup{};
        startup.cb = sizeof(startup);
        startup.dwFlags = STARTF_USESTDHANDLES;
        startup.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
        startup.hStdOutput = readPipe_;
        startup.hStdError = GetStdHandle(STD_ERROR_HANDLE);
        PROCESS_INFORMATION process{};
        const BOOL created = CreateProcessW(ffmpeg.c_str(), mutableCommand.data(), nullptr, nullptr, TRUE,
            CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT, nullptr, nullptr, &startup, &process);
        CloseHandle(readPipe_);
        readPipe_ = childRead;
        if (!created) { CloseHandle(readPipe_); readPipe_ = nullptr; return false; }
        process_ = process.hProcess;
        CloseHandle(process.hThread);
        return true;
    }
    bool read(float* destination, ma_uint32 frames, ma_uint32& readFrames,
              const std::atomic<bool>& stopping) {
        readFrames = 0;
        const DWORD bytesWanted = frames * kChannels * sizeof(float);
        auto* bytes = reinterpret_cast<unsigned char*>(destination);
        DWORD total = carryBytes_;
        if (carryBytes_) std::memcpy(bytes, carry_.data(), carryBytes_);
        carryBytes_ = 0;
        while (total < bytesWanted) {
            if (stopping.load(std::memory_order_acquire)) break;
            DWORD available = 0;
            if (!PeekNamedPipe(readPipe_, nullptr, 0, nullptr, &available, nullptr)) break;
            const DWORD wanted = bytesWanted - total;
            if (available < wanted && (!process_ || WaitForSingleObject(process_, 0) != WAIT_OBJECT_0)) {
                Sleep(1);
                continue;
            }
            const DWORD toRead = std::min<DWORD>(wanted, available);
            DWORD got = 0;
            if (!ReadFile(readPipe_, bytes + total, toRead, &got, nullptr) || got == 0) break;
            total += got;
        }
        const DWORD aligned = total - (total % (kChannels * sizeof(float)));
        carryBytes_ = total - aligned;
        if (carryBytes_) std::memcpy(carry_.data(), bytes + aligned, carryBytes_);
        readFrames = aligned / (kChannels * sizeof(float));
        return total == bytesWanted || readFrames > 0;
    }
    void stop() {
        if (process_) {
            if (WaitForSingleObject(process_, 0) == WAIT_TIMEOUT) {
                TerminateProcess(process_, 0);
                WaitForSingleObject(process_, 1000);
            }
            CloseHandle(process_); process_ = nullptr;
        }
        if (readPipe_) { CloseHandle(readPipe_); readPipe_ = nullptr; }
    }
private:
    HANDLE process_ = nullptr;
    HANDLE readPipe_ = nullptr;
    std::array<unsigned char, kChannels * sizeof(float)> carry_{};
    DWORD carryBytes_ = 0;
};

std::wstring utf8ToWide(const std::string& text) {
    if (text.empty()) return {};
    const int required = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS,
                                              text.data(), static_cast<int>(text.size()),
                                              nullptr, 0);
    if (required <= 0) throw std::runtime_error("invalid UTF-8 path");
    std::wstring result(static_cast<std::size_t>(required), L'\0');
    if (MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text.data(),
                            static_cast<int>(text.size()), result.data(), required) != required) {
        throw std::runtime_error("could not convert UTF-8 path");
    }
    return result;
}

// Single-producer/single-consumer ring: the decoder worker writes and the
// miniaudio callback reads. reset() is only called while playback is stopped.
class PcmRing final {
public:
    PcmRing() : samples_(kRingFrames * kChannels, 0.0f) {}

    std::size_t readableFrames() const noexcept {
        const auto write = write_.load(std::memory_order_acquire);
        const auto read = read_.load(std::memory_order_relaxed);
        return static_cast<std::size_t>(write - read);
    }

    std::size_t writableFrames() const noexcept {
        const auto write = write_.load(std::memory_order_relaxed);
        const auto read = read_.load(std::memory_order_acquire);
        const auto used = static_cast<std::size_t>(write - read);
        return used >= kRingFrames ? 0 : kRingFrames - used;
    }

    std::size_t write(const float* source, std::size_t frames) noexcept {
        const auto write = write_.load(std::memory_order_relaxed);
        const auto read = read_.load(std::memory_order_acquire);
        const auto available = kRingFrames - static_cast<std::size_t>(write - read);
        const auto count = std::min(frames, available);
        const auto index = static_cast<std::size_t>(write % kRingFrames);
        const auto first = std::min(count, kRingFrames - index);
        std::memcpy(samples_.data() + index * kChannels, source,
                    first * kChannels * sizeof(float));
        if (count > first) {
            std::memcpy(samples_.data(), source + first * kChannels,
                        (count - first) * kChannels * sizeof(float));
        }
        write_.store(write + count, std::memory_order_release);
        return count;
    }

    std::size_t read(float* destination, std::size_t frames) noexcept {
        const auto read = read_.load(std::memory_order_relaxed);
        const auto write = write_.load(std::memory_order_acquire);
        const auto count = std::min(frames, static_cast<std::size_t>(write - read));
        const auto index = static_cast<std::size_t>(read % kRingFrames);
        const auto first = std::min(count, kRingFrames - index);
        std::memcpy(destination, samples_.data() + index * kChannels,
                    first * kChannels * sizeof(float));
        if (count > first) {
            std::memcpy(destination + first * kChannels, samples_.data(),
                        (count - first) * kChannels * sizeof(float));
        }
        read_.store(read + count, std::memory_order_release);
        return count;
    }

    void reset() noexcept {
        read_.store(0, std::memory_order_relaxed);
        write_.store(0, std::memory_order_release);
    }

private:
    std::vector<float> samples_;
    std::atomic<std::uint64_t> read_{0};
    std::atomic<std::uint64_t> write_{0};
};

struct DecodeResult {
    bool ok = false;
    ma_uint64 lengthFrames = 0;
    std::string error;
};

struct DecoderTask {
    enum class Kind { Load, Seek, Transform, Loop, Close, Shutdown } kind;
    std::string path;
    ma_uint64 frame = 0;
    ma_uint64 loopStartFrame = 0;
    ma_uint64 loopEndFrame = 0;
    double rate = 1.0;
    double pitch = 0.0;
    std::shared_ptr<std::promise<DecodeResult>> completion;
};

class AudioEngine final {
public:
    AudioEngine()
        : decoderThread_([this] { decoderLoop(); }),
          outputThread_([this] { outputLoop(); }),
          tickThread_([this] { tickLoop(); }) {}

    ~AudioEngine() { shutdown(); }

    int run() {
        std::string line;
        std::int64_t lastRequestId = 0;
        while (std::getline(std::cin, line)) {
            if (line.size() > kMaxLineBytes) {
                std::fputs("native audio request frame too large\n", stderr);
                shutdown();
                return 1;
            }
            Json request;
            try {
                request = Json::parse(line);
            } catch (const std::exception&) {
                std::fputs("native audio received invalid JSON\n", stderr);
                shutdown();
                return 1;
            }
            if (!request.is_object() || !request.contains("id") ||
                !request["id"].is_number_integer() || request["id"].is_boolean()) {
                std::fputs("native audio received an invalid v1 request ID\n", stderr);
                shutdown();
                return 1;
            }
            const auto rawId = request["id"].get<std::int64_t>();
            if (rawId <= 0) {
                std::fputs("native audio received an invalid v1 request ID\n", stderr);
                shutdown();
                return 1;
            }
            if (rawId <= lastRequestId) {
                std::fputs("native audio received a non-monotonic v1 request ID\n", stderr);
                shutdown();
                return 1;
            }
            lastRequestId = rawId;
            if (process(request, rawId)) {
                shutdown();
                return 0;
            }
        }
        shutdown();
        return 0;
    }

private:
    static void notificationCallback(const ma_device_notification* notification) {
        if (!notification || !notification->pDevice) return;
        auto* self = static_cast<AudioEngine*>(notification->pDevice->pUserData);
        if (self && notification->type == ma_device_notification_type_stopped &&
            self->callbackPlaying_.load(std::memory_order_acquire)) {
            self->unexpectedDeviceStop_.store(true, std::memory_order_release);
        }
    }

    static void dataCallback(ma_device* device, void* output, const void*, ma_uint32 frameCount) {
        auto* self = static_cast<AudioEngine*>(device->pUserData);
        auto* destination = static_cast<float*>(output);
        const auto samples = static_cast<std::size_t>(frameCount) * kChannels;
        std::fill_n(destination, samples, 0.0f);
        if (!self->callbackPlaying_.load(std::memory_order_acquire)) return;

        const auto readFrames = self->ring_.read(destination, frameCount);
        if (readFrames != 0) {
            const float volume = self->callbackVolume_.load(std::memory_order_relaxed);
            if (volume != 1.0f) {
                const auto readSamples = readFrames * kChannels;
                for (std::size_t i = 0; i < readSamples; ++i) destination[i] *= volume;
            }
            self->consumedFrames_.fetch_add(readFrames, std::memory_order_release);
        }
        if (readFrames < frameCount && self->decoderEof_.load(std::memory_order_acquire) &&
            self->ring_.readableFrames() == 0) {
            self->playbackFinished_.store(true, std::memory_order_release);
        }
    }

    void enqueue(Json frame) {
        {
            std::lock_guard<std::mutex> lock(outputMutex_);
            if (outputStopping_) return;
            outputQueue_.push_back(std::move(frame));
        }
        outputCv_.notify_one();
    }

    void outputLoop() {
        std::uint64_t seq = 0;
        for (;;) {
            Json frame;
            {
                std::unique_lock<std::mutex> lock(outputMutex_);
                outputCv_.wait(lock, [this] { return outputStopping_ || !outputQueue_.empty(); });
                if (outputQueue_.empty() && outputStopping_) return;
                frame = std::move(outputQueue_.front());
                outputQueue_.pop_front();
            }
            frame["v"] = 1;
            frame["seq"] = ++seq;
            try {
                const std::string bytes = frame.dump();
                std::cout.write(bytes.data(), static_cast<std::streamsize>(bytes.size()));
                std::cout.put('\n');
                std::cout.flush();
            } catch (const std::exception&) {
                std::fputs("native audio could not write a v1 frame\n", stderr);
                return;
            }
        }
    }

    void decoderLoop() {
        ma_decoder decoder{};
        FfmpegPcmStream ffmpegStream;
        std::wstring sourcePath, ffmpegPath;
        bool usingFfmpeg = false;
        bool initialized = false;
        ma_uint64 lengthFrames = 0;
        std::array<float, kChunkFrames * kChannels> scratch{};
        std::array<float, kChunkFrames * 4 * kChannels> processed{};
        soundtouch::SoundTouch stretcher;
        stretcher.setChannels(kChannels);
        stretcher.setSampleRate(kSampleRate);
        stretcher.setTempo(1.0);
        stretcher.setPitchSemiTones(0.0);
        bool flushed = false;
        bool stretcherActive = false;
        std::vector<float> loopPcm;
        ma_uint64 loopStartFrame = 0, loopEndFrame = 0, sourceFrame = 0, loopFromFrame = 0;
        bool looping = false;
        auto clearLoopSource = [&] {
            loopPcm.clear();
            loopStartFrame = loopEndFrame = sourceFrame = loopFromFrame = 0;
            looping = false;
        };
        auto configureStretcher = [&](double rate, double pitch) {
            stretcher.clear();
            stretcher.setTempo(rate);
            stretcher.setPitchSemiTones(pitch);
            flushed = false;
            // Unity-speed, original-pitch playback should not pass through time-stretch DSP.
            stretcherActive = std::abs(rate - 1.0) > 1e-9 || std::abs(pitch) > 1e-9;
            const int latency = stretcherActive ? stretcher.getSetting(SETTING_INITIAL_LATENCY) : 0;
            dspLatencyFrames_.store(latency > 0 ? static_cast<std::uint64_t>(latency) : 0,
                                    std::memory_order_release);
        };

        for (;;) {
            std::unique_ptr<DecoderTask> task;
            {
                std::unique_lock<std::mutex> lock(decoderMutex_);
                if (decoderTasks_.empty()) {
                    decoderCv_.wait_for(lock, std::chrono::milliseconds(3), [this] {
                        return decoderStopping_ || !decoderTasks_.empty();
                    });
                }
                if (!decoderTasks_.empty()) {
                    task = std::move(decoderTasks_.front());
                    decoderTasks_.pop_front();
                } else if (decoderStopping_) {
                    break;
                }
            }

            if (task) {
                DecodeResult result;
                if (task->kind == DecoderTask::Kind::Shutdown) {
                    if (initialized && !usingFfmpeg) {
                        ma_decoder_uninit(&decoder);
                        initialized = false;
                    }
                    ffmpegStream.stop();
                    usingFfmpeg = false;
                    sourcePath.clear();
                    ffmpegPath.clear();
                    if (task->completion) task->completion->set_value(result);
                    break;
                }
                if (task->kind == DecoderTask::Kind::Close) {
                    if (initialized && !usingFfmpeg) {
                        ma_decoder_uninit(&decoder);
                        initialized = false;
                    }
                    ffmpegStream.stop();
                    usingFfmpeg = false;
                    sourcePath.clear();
                    ffmpegPath.clear();
                    initialized = false;
                    lengthFrames = 0;
                    clearLoopSource();
                    ring_.reset();
                    decoderEof_.store(false, std::memory_order_release);
                    result.ok = true;
                } else if (task->kind == DecoderTask::Kind::Load) {
                    if (initialized && !usingFfmpeg) {
                        ma_decoder_uninit(&decoder);
                        initialized = false;
                    }
                    ffmpegStream.stop();
                    usingFfmpeg = false;
                    sourcePath.clear();
                    ffmpegPath.clear();
                    initialized = false;
                    lengthFrames = 0;
                    clearLoopSource();
                    ring_.reset();
                    decoderEof_.store(false, std::memory_order_release);
                    try {
                        const auto path = utf8ToWide(task->path);
                        auto extension = std::filesystem::path(path).extension().wstring();
                        std::transform(extension.begin(), extension.end(), extension.begin(),
                            [](wchar_t ch) { return static_cast<wchar_t>(std::towlower(ch)); });
                        sourcePath = path;
                        usingFfmpeg = extension == L".m4a" || extension == L".aac" || extension == L".ogg";
                        ma_uint64 total = 0;
                        if (usingFfmpeg) {
                            ffmpegPath = findFfmpegPath();
                            if (ffmpegPath.empty() || !probeDuration(ffmpegPath, path, total) ||
                                !ffmpegStream.start(ffmpegPath, path, 0)) {
                                result.error = "load failed";
                            } else {
                                lengthFrames = total;
                                sourceFrame = 0;
                                configureStretcher(1.0, 0.0);
                                initialized = true;
                                result.ok = true;
                                result.lengthFrames = total;
                            }
                        } else {
                            const auto config = ma_decoder_config_init(ma_format_f32, kChannels, kSampleRate);
                            const auto openResult = ma_decoder_init_file_w(path.c_str(), &config, &decoder);
                            if (openResult == MA_SUCCESS &&
                                ma_decoder_get_length_in_pcm_frames(&decoder, &total) == MA_SUCCESS && total > 0) {
                                lengthFrames = total;
                                sourceFrame = 0;
                                configureStretcher(1.0, 0.0);
                                initialized = true;
                                result.ok = true;
                                result.lengthFrames = total;
                            } else {
                                if (openResult == MA_SUCCESS) ma_decoder_uninit(&decoder);
                                result.error = "load failed";
                            }
                        }
                    } catch (const std::exception&) {
                        result.error = "load failed";
                    }
                } else if (task->kind == DecoderTask::Kind::Seek ||
                           task->kind == DecoderTask::Kind::Transform) {
                    if (!initialized) {
                        result.error = "not loaded";
                    } else {
                        const ma_uint64 target = std::min(task->frame, lengthFrames);
                        const auto seekResult = usingFfmpeg
                            ? (ffmpegStream.start(ffmpegPath, sourcePath, target) ? MA_SUCCESS : MA_ERROR)
                            : ma_decoder_seek_to_pcm_frame(&decoder, target);
                        if (seekResult == MA_SUCCESS) {
                            ring_.reset();
                            clearLoopSource();
                            sourceFrame = target;
                            configureStretcher(task->rate, task->pitch);
                            decoderEof_.store(target >= lengthFrames, std::memory_order_release);
                            result.ok = true;
                            result.lengthFrames = lengthFrames;
                        } else {
                            result.error = "native audio operation failed";
                        }
                    }
                } else if (task->kind == DecoderTask::Kind::Loop) {
                    if (!initialized || task->loopEndFrame <= task->loopStartFrame ||
                        task->loopEndFrame - task->loopStartFrame > kSampleRate * 60) {
                        result.error = "native audio operation failed";
                    } else {
                        const auto count = task->loopEndFrame - task->loopStartFrame;
                        std::vector<float> pcm(static_cast<std::size_t>(count) * kChannels);
                        const auto seekStart = usingFfmpeg
                            ? (ffmpegStream.start(ffmpegPath, sourcePath, task->loopStartFrame) ? MA_SUCCESS : MA_ERROR)
                            : ma_decoder_seek_to_pcm_frame(&decoder, task->loopStartFrame);
                        ma_uint64 decoded = 0;
                        while (seekStart == MA_SUCCESS && decoded < count) {
                            ma_uint64 got = 0;
                            const auto want = static_cast<ma_uint32>(std::min<ma_uint64>(kChunkFrames, count - decoded));
                            ma_result readResult = MA_SUCCESS;
                            if (usingFfmpeg) {
                                ma_uint32 got32 = 0;
                                if (!ffmpegStream.read(pcm.data() + static_cast<std::size_t>(decoded) * kChannels,
                                                       want, got32, decoderStopping_)) readResult = MA_ERROR;
                                else got = got32;
                            } else {
                                readResult = ma_decoder_read_pcm_frames(&decoder,
                                    pcm.data() + static_cast<std::size_t>(decoded) * kChannels, want, &got);
                            }
                            decoded += got;
                            if (readResult != MA_SUCCESS || got == 0) break;
                        }
                        const auto from = std::clamp(task->frame, task->loopStartFrame, task->loopEndFrame - 1);
                        const auto restore = usingFfmpeg
                            ? (ffmpegStream.start(ffmpegPath, sourcePath, from) ? MA_SUCCESS : MA_ERROR)
                            : ma_decoder_seek_to_pcm_frame(&decoder, from);
                        if (seekStart == MA_SUCCESS && decoded == count && restore == MA_SUCCESS) {
                            ring_.reset();
                            clearLoopSource();
                            loopPcm = std::move(pcm);
                            loopStartFrame = task->loopStartFrame;
                            loopEndFrame = task->loopEndFrame;
                            sourceFrame = from;
                            loopFromFrame = from;
                            looping = true;
                            configureStretcher(task->rate, task->pitch);
                            decoderEof_.store(false, std::memory_order_release);
                            result.ok = true;
                            result.lengthFrames = lengthFrames;
                        } else {
                            result.error = "native audio operation failed";
                        }
                    }
                }
                if (task->completion) task->completion->set_value(result);
                continue;
            }

            if (initialized && !decoderEof_.load(std::memory_order_acquire) &&
                ring_.writableFrames() >= kChunkFrames) {
                if (!stretcherActive) {
                    if (looping) {
                        if (sourceFrame >= loopEndFrame) sourceFrame = loopStartFrame;
                        const auto offset = sourceFrame - loopStartFrame;
                        const auto count = std::min<ma_uint64>(kChunkFrames, loopEndFrame - sourceFrame);
                        const auto written = ring_.write(
                            loopPcm.data() + static_cast<std::size_t>(offset) * kChannels,
                            static_cast<std::size_t>(count));
                        sourceFrame += written;
                    } else {
                        ma_uint64 framesRead = 0;
                        ma_result readResult = MA_SUCCESS;
                        if (usingFfmpeg) {
                            ma_uint32 read32 = 0;
                            if (!ffmpegStream.read(scratch.data(), static_cast<ma_uint32>(kChunkFrames),
                                                   read32, decoderStopping_)) readResult = MA_ERROR;
                            framesRead = read32;
                        } else {
                            readResult = ma_decoder_read_pcm_frames(
                                &decoder, scratch.data(), static_cast<ma_uint64>(kChunkFrames), &framesRead);
                        }
                        if (framesRead > 0) {
                            const auto written = ring_.write(scratch.data(), static_cast<std::size_t>(framesRead));
                            sourceFrame += written;
                        }
                        if (readResult != MA_SUCCESS || framesRead == 0) {
                            decoderEof_.store(true, std::memory_order_release);
                            if (readResult != MA_SUCCESS) std::fputs("native audio decoder read failed\n", stderr);
                        }
                    }
                } else {
                    const auto writable = ring_.writableFrames();
                    const auto available = stretcher.numSamples();
                    if (available > 0) {
                        const auto maxFrames = static_cast<ma_uint32>(processed.size() / kChannels);
                        // Do not remove SoundTouch samples unless the ring can hold them all.
                        const auto frames = stretcher.receiveSamples(processed.data(),
                            std::min<ma_uint32>({available, maxFrames, static_cast<ma_uint32>(writable)}));
                        if (frames > 0) {
                            const auto written = ring_.write(processed.data(), frames);
                            if (written != frames) std::fputs("native audio ring write mismatch\n", stderr);
                        }
                    } else if (!flushed) {
                        if (looping) {
                            if (sourceFrame >= loopEndFrame) sourceFrame = loopStartFrame;
                            const auto offset = sourceFrame - loopStartFrame;
                            const auto count = std::min<ma_uint64>(kChunkFrames, loopEndFrame - sourceFrame);
                            stretcher.putSamples(loopPcm.data() + static_cast<std::size_t>(offset) * kChannels,
                                                 static_cast<ma_uint32>(count));
                            sourceFrame += count;
                        } else {
                            ma_uint64 framesRead = 0;
                            ma_result readResult = MA_SUCCESS;
                            if (usingFfmpeg) {
                                ma_uint32 read32 = 0;
                                if (!ffmpegStream.read(scratch.data(), static_cast<ma_uint32>(kChunkFrames),
                                                       read32, decoderStopping_)) readResult = MA_ERROR;
                                framesRead = read32;
                            } else {
                                readResult = ma_decoder_read_pcm_frames(
                                    &decoder, scratch.data(), static_cast<ma_uint64>(kChunkFrames), &framesRead);
                            }
                            if (readResult != MA_SUCCESS || framesRead == 0) {
                                stretcher.flush();
                                flushed = true;
                                if (readResult != MA_SUCCESS) std::fputs("native audio decoder read failed\n", stderr);
                            } else {
                                sourceFrame += framesRead;
                                stretcher.putSamples(scratch.data(), static_cast<ma_uint32>(framesRead));
                            }
                        }
                    } else {
                        decoderEof_.store(true, std::memory_order_release);
                    }
                }
            }
        }
        if (initialized && !usingFfmpeg) ma_decoder_uninit(&decoder);
        ffmpegStream.stop();
    }

    DecodeResult submitDecoderTask(DecoderTask::Kind kind, std::string path = {}, ma_uint64 frame = 0,
                                   double rate = 1.0, double pitch = 0.0,
                                   ma_uint64 loopStart = 0, ma_uint64 loopEnd = 0) {
        auto task = std::make_unique<DecoderTask>();
        task->kind = kind;
        task->path = std::move(path);
        task->frame = frame;
        task->rate = rate;
        task->pitch = pitch;
        task->loopStartFrame = loopStart;
        task->loopEndFrame = loopEnd;
        task->completion = std::make_shared<std::promise<DecodeResult>>();
        auto future = task->completion->get_future();
        {
            std::lock_guard<std::mutex> lock(decoderMutex_);
            if (decoderStopping_) return {false, 0, "native audio operation failed"};
            decoderTasks_.push_back(std::move(task));
        }
        decoderCv_.notify_one();
        return future.get();
    }

    bool ensureDevice() {
        if (deviceInitialized_) return !engineFailed_;
        ma_device_config config = ma_device_config_init(ma_device_type_playback);
        config.playback.format = ma_format_f32;
        config.playback.channels = kChannels;
        config.sampleRate = kSampleRate;
        config.dataCallback = &AudioEngine::dataCallback;
        config.notificationCallback = &AudioEngine::notificationCallback;
        config.pUserData = this;
        const auto result = ma_device_init(nullptr, &config, &device_);
        if (result != MA_SUCCESS) {
            std::fprintf(stderr, "native audio device init failed: %s\n", ma_result_description(result));
            return false;
        }
        deviceInitialized_ = true;
        return true;
    }

    bool startDevice() {
        if (!deviceInitialized_) return false;
        callbackPlaying_.store(true, std::memory_order_release);
        const auto result = ma_device_start(&device_);
        if (result != MA_SUCCESS) {
            callbackPlaying_.store(false, std::memory_order_release);
            std::fprintf(stderr, "native audio device start failed: %s\n", ma_result_description(result));
            return false;
        }
        return true;
    }

    void stopDevice() {
        callbackPlaying_.store(false, std::memory_order_release);
        if (deviceInitialized_ && ma_device_get_state(&device_) == ma_device_state_started) {
            const auto result = ma_device_stop(&device_);
            if (result != MA_SUCCESS) {
                std::fprintf(stderr, "native audio device stop failed: %s\n", ma_result_description(result));
            }
        }
    }

    double currentSeconds() const {
        if (!loaded_) return 0.0;
        const auto base = static_cast<std::int64_t>(baseFrame_.load(std::memory_order_acquire));
        const double rate = callbackRate_.load(std::memory_order_acquire);
        const auto output = consumedFrames_.load(std::memory_order_acquire);
        const auto sourceElapsed = static_cast<std::int64_t>(output * rate) -
            static_cast<std::int64_t>(dspLatencyFrames_.load(std::memory_order_acquire));
        auto frame = static_cast<std::uint64_t>(std::max<std::int64_t>(base, base + sourceElapsed));
        if (loopActive_) {
            const auto start = static_cast<std::uint64_t>(loopStart_ * kSampleRate);
            const auto end = static_cast<std::uint64_t>(loopEnd_ * kSampleRate);
            if (end > start && frame >= end) frame = start + ((frame - end) % (end - start));
        }
        return std::min(duration_, static_cast<double>(frame) / kSampleRate);
    }

    Json snapshot() const {
        return Json{
            {"state", playing_ ? "playing" : (ended_ ? "ended" : "paused")},
            {"current", currentSeconds()},
            {"duration", duration_},
            {"volume", volume_},
            {"rate", rate_},
            {"pitch", pitch_},
            {"loop", loopActive_},
            {"loop_start", loopActive_ ? loopStart_ : 0.0},
            {"loop_end", loopActive_ ? loopEnd_ : 0.0},
            {"ended", ended_},
            {"engine", deviceInitialized_ && !engineFailed_}
        };
    }

    void emitReply(std::int64_t id, bool ok, const std::string& error = {}) {
        Json reply = snapshot();
        reply["type"] = "reply";
        reply["id"] = id;
        reply["ok"] = ok;
        reply["load_id"] = activeLoadId_ ? Json(*activeLoadId_) : Json(nullptr);
        if (!ok) reply["error"] = error;
        enqueue(std::move(reply));
    }

    void emitState(std::int64_t id) {
        Json event = snapshot();
        event["type"] = "event";
        event["event"] = "state";
        event["load_id"] = activeLoadId_ ? Json(*activeLoadId_) : Json(nullptr);
        event["cause_id"] = id;
        enqueue(std::move(event));
    }

    void emitTick(const char* name) {
        Json event = snapshot();
        event["type"] = "event";
        event["event"] = name;
        event["load_id"] = activeLoadId_ ? Json(*activeLoadId_) : Json(nullptr);
        enqueue(std::move(event));
    }

    void emitEngineFailure() {
        const bool wasPlaying = playing_;
        engineFailed_ = true;
        callbackPlaying_.store(false, std::memory_order_release);
        playing_ = false;
        loopActive_ = false;
        loopStart_ = loopEnd_ = 0.0;
        Json engine = snapshot();
        engine["type"] = "event";
        engine["event"] = "engine";
        engine["running"] = false;
        engine["load_id"] = activeLoadId_ ? Json(*activeLoadId_) : Json(nullptr);
        enqueue(std::move(engine));
        if (wasPlaying) {
            Json error = snapshot();
            error["type"] = "event";
            error["event"] = "error";
            error["code"] = "native_engine_stopped";
            error["error"] = "audio engine stopped";
            error["load_id"] = activeLoadId_ ? Json(*activeLoadId_) : Json(nullptr);
            enqueue(std::move(error));
        }
    }

    void tickLoop() {
        while (!tickStopping_.load(std::memory_order_acquire)) {
            std::this_thread::sleep_for(std::chrono::milliseconds(250));
            if (tickStopping_.load(std::memory_order_acquire)) break;
            std::lock_guard<std::mutex> lock(stateMutex_);
            if (unexpectedDeviceStop_.exchange(false, std::memory_order_acq_rel)) {
                stopDevice();
                emitEngineFailure();
                continue;
            }
            if (!loopActive_ && playbackFinished_.exchange(false, std::memory_order_acq_rel) && playing_) {
                stopDevice();
                playing_ = false;
                ended_ = true;
                baseFrame_.store(totalFrames_, std::memory_order_release);
                consumedFrames_.store(0, std::memory_order_release);
                emitTick("ended");
                continue;
            }
            if (playing_) emitTick("current");
        }
    }

    static bool getFiniteNumber(const Json& request, const char* key, double& value) {
        const auto it = request.find(key);
        if (it == request.end() || !it->is_number()) return false;
        value = it->get<double>();
        return std::isfinite(value);
    }

    bool process(const Json& request, std::int64_t id) {
        const auto command = request.value("cmd", std::string{});
        std::lock_guard<std::mutex> lock(stateMutex_);
        bool ok = true;
        std::string error;

        if (command == "load") {
            stopDevice();
            playing_ = false;
            ended_ = false;
            loopActive_ = false;
            loopStart_ = loopEnd_ = 0.0;
            unexpectedDeviceStop_.store(false, std::memory_order_release);
            loaded_ = false;
            duration_ = 0.0;
            totalFrames_ = 0;
            baseFrame_.store(0, std::memory_order_release);
            consumedFrames_.store(0, std::memory_order_release);
            playbackFinished_.store(false, std::memory_order_release);
            decoderEof_.store(false, std::memory_order_release);
            const auto pathIt = request.find("path");
            if (pathIt == request.end() || !pathIt->is_string() || pathIt->get<std::string>().empty()) {
                (void)submitDecoderTask(DecoderTask::Kind::Close);
                activeLoadId_.reset();
                ok = false;
                error = "missing path";
            } else {
                auto result = submitDecoderTask(DecoderTask::Kind::Load, pathIt->get<std::string>());
                if (!result.ok || !ensureDevice()) {
                    (void)submitDecoderTask(DecoderTask::Kind::Close);
                    activeLoadId_.reset();
                    ok = false;
                    error = "load failed";
                } else {
                    loaded_ = true;
                    totalFrames_ = result.lengthFrames;
                    duration_ = static_cast<double>(totalFrames_) / kSampleRate;
                    activeLoadId_ = id;
                    rate_ = 1.0;
                    pitch_ = 0.0;
                    callbackRate_.store(rate_, std::memory_order_release);
                    volumeAtomicUpdate();
                }
            }
        } else if (command == "play") {
            if (!loaded_) {
                ok = false; error = "not loaded";
            } else {
                if (ended_ || currentSeconds() >= duration_) {
                    auto result = submitDecoderTask(DecoderTask::Kind::Seek, {}, 0, rate_, pitch_ / 100.0);
                    if (!result.ok) { ok = false; error = result.error; }
                    else {
                        baseFrame_.store(0, std::memory_order_release);
                        consumedFrames_.store(0, std::memory_order_release);
                        playbackFinished_.store(false, std::memory_order_release);
                        ended_ = false;
                    }
                }
                if (ok && !playing_) {
                    if (!startDevice()) { ok = false; error = "audio engine stopped"; }
                    else playing_ = true;
                }
            }
        } else if (command == "pause") {
            if (playing_) {
                stopDevice();
                playing_ = false;
            }
        } else if (command == "seek") {
            if (!loaded_) {
                ok = false; error = "not loaded";
            } else {
                double seconds = 0.0;
                if (!getFiniteNumber(request, "seconds", seconds)) seconds = 0.0;
                const bool wasPlaying = playing_;
                if (wasPlaying) {
                    stopDevice();
                    playing_ = false;
                }
                const auto target = static_cast<ma_uint64>(
                    std::clamp(seconds, 0.0, duration_) * kSampleRate);
                auto result = submitDecoderTask(DecoderTask::Kind::Seek, {}, target, rate_, pitch_ / 100.0);
                if (!result.ok) {
                    ok = false; error = result.error;
                } else {
                    baseFrame_.store(target, std::memory_order_release);
                    consumedFrames_.store(0, std::memory_order_release);
                    playbackFinished_.store(false, std::memory_order_release);
                    ended_ = target >= totalFrames_;
                    loopActive_ = false;
                    loopStart_ = loopEnd_ = 0.0;
                    playing_ = false;
                    if (wasPlaying && !ended_) {
                        if (!startDevice()) { ok = false; error = "audio engine stopped"; }
                        else playing_ = true;
                    }
                }
            }
        } else if (command == "volume") {
            double value = 1.0;
            if (!getFiniteNumber(request, "value", value)) value = 1.0;
            volume_ = std::clamp(value, 0.0, 1.0);
            volumeAtomicUpdate();
        } else if (command == "transform") {
            if (!loaded_) {
                ok = false; error = "not loaded";
            } else {
                double requestedRate = 1.0, key = 0.0;
                if (!getFiniteNumber(request, "rate", requestedRate)) requestedRate = 1.0;
                if (!getFiniteNumber(request, "key", key)) key = 0.0;
                const double targetRate = std::clamp(requestedRate, 0.5, 1.25);
                const double targetPitch = std::clamp(key, -12.0, 12.0);
                const bool wasPlaying = playing_;
                if (wasPlaying) { stopDevice(); playing_ = false; }
                const auto targetFrame = static_cast<ma_uint64>(currentSeconds() * kSampleRate);
                auto result = submitDecoderTask(DecoderTask::Kind::Transform, {}, targetFrame,
                                                targetRate, targetPitch);
                if (!result.ok) {
                    ok = false; error = result.error;
                } else {
                    baseFrame_.store(targetFrame, std::memory_order_release);
                    consumedFrames_.store(0, std::memory_order_release);
                    playbackFinished_.store(false, std::memory_order_release);
                    rate_ = targetRate;
                    pitch_ = targetPitch * 100.0;
                    callbackRate_.store(rate_, std::memory_order_release);
                    ended_ = targetFrame >= totalFrames_;
                    loopActive_ = false;
                    loopStart_ = loopEnd_ = 0.0;
                    if (wasPlaying && !ended_) {
                        if (!startDevice()) { ok = false; error = "audio engine stopped"; }
                        else playing_ = true;
                    }
                }
            }
        } else if (command == "loop") {
            if (!loaded_) {
                ok = false; error = "not loaded";
            } else {
                double start = 0.0, end = duration_, from = -1.0;
                if (!getFiniteNumber(request, "start", start) || !getFiniteNumber(request, "end", end)) {
                    ok = false; error = "native audio operation failed";
                } else {
                    getFiniteNumber(request, "from", from);
                    start = std::clamp(start, 0.0, duration_);
                    end = std::clamp(end, 0.0, duration_);
                    if (end - start < 0.05) {
                        ok = false; error = "loop too short";
                    } else if (end - start > 60.0) {
                        ok = false; error = "loop buffer failed";
                    } else {
                        const bool wasPlaying = playing_;
                        if (wasPlaying) { stopDevice(); playing_ = false; }
                        const auto fromFrame = static_cast<ma_uint64>(
                            std::clamp(from < 0.0 ? currentSeconds() : from, start, end) * kSampleRate);
                        const auto startFrame = static_cast<ma_uint64>(start * kSampleRate);
                        const auto endFrame = static_cast<ma_uint64>(end * kSampleRate);
                        const auto result = submitDecoderTask(DecoderTask::Kind::Loop, {}, fromFrame,
                            rate_, pitch_ / 100.0, startFrame, endFrame);
                        if (!result.ok) { ok = false; error = result.error; }
                        else {
                            baseFrame_.store(fromFrame, std::memory_order_release);
                            consumedFrames_.store(0, std::memory_order_release);
                            playbackFinished_.store(false, std::memory_order_release);
                            loopActive_ = true;
                            loopStart_ = start;
                            loopEnd_ = end;
                            ended_ = false;
                            if (wasPlaying) {
                                if (!startDevice()) { ok = false; error = "audio engine stopped"; }
                                else playing_ = true;
                            }
                        }
                    }
                }
            }
        } else if (command == "clear_loop") {
            if (loopActive_ && loaded_) {
                const bool wasPlaying = playing_;
                if (wasPlaying) { stopDevice(); playing_ = false; }
                const auto target = static_cast<ma_uint64>(currentSeconds() * kSampleRate);
                const auto result = submitDecoderTask(DecoderTask::Kind::Seek, {}, target, rate_, pitch_ / 100.0);
                if (!result.ok) { ok = false; error = result.error; }
                else {
                    baseFrame_.store(target, std::memory_order_release);
                    consumedFrames_.store(0, std::memory_order_release);
                    loopActive_ = false;
                    loopStart_ = loopEnd_ = 0.0;
                    ended_ = target >= totalFrames_;
                    if (wasPlaying && !ended_) {
                        if (!startDevice()) { ok = false; error = "audio engine stopped"; }
                        else playing_ = true;
                    }
                }
            }
        } else if (command == "status") {
            // status only produces a reply, without a state event.
        } else if (command == "stop") {
            if (playing_) stopDevice();
            playing_ = false;
            ended_ = false;
            loopActive_ = false;
            loopStart_ = loopEnd_ = 0.0;
            playbackFinished_.store(false, std::memory_order_release);
            if (loaded_) {
                const auto result = submitDecoderTask(DecoderTask::Kind::Seek, {}, 0, rate_, pitch_ / 100.0);
                if (result.ok) {
                    baseFrame_.store(0, std::memory_order_release);
                    consumedFrames_.store(0, std::memory_order_release);
                } else { ok = false; error = result.error; }
            }
        } else if (command == "quit") {
            if (playing_) stopDevice();
            playing_ = false;
            emitState(id);
            emitReply(id, true);
            return true;
        } else {
            ok = false; error = "native audio operation failed";
        }

        if (ok && command != "status") emitState(id);
        emitReply(id, ok, error);
        return false;
    }

    void volumeAtomicUpdate() {
        callbackVolume_.store(static_cast<float>(volume_), std::memory_order_release);
    }

    void shutdown() {
        bool expected = false;
        if (!shutdownStarted_.compare_exchange_strong(expected, true)) return;
        {
            std::lock_guard<std::mutex> lock(stateMutex_);
            playing_ = false;
            stopDevice();
        }
        tickStopping_.store(true, std::memory_order_release);
        if (tickThread_.joinable()) tickThread_.join();

        {
            std::lock_guard<std::mutex> lock(decoderMutex_);
            decoderStopping_ = true;
        }
        decoderCv_.notify_one();
        if (decoderThread_.joinable()) decoderThread_.join();

        if (deviceInitialized_) {
            ma_device_uninit(&device_);
            deviceInitialized_ = false;
        }
        {
            std::lock_guard<std::mutex> lock(outputMutex_);
            outputStopping_ = true;
        }
        outputCv_.notify_one();
        if (outputThread_.joinable()) outputThread_.join();
    }

    PcmRing ring_;
    std::atomic<bool> callbackPlaying_{false};
    std::atomic<float> callbackVolume_{1.0f};
    std::atomic<double> callbackRate_{1.0};
    std::atomic<std::uint64_t> consumedFrames_{0};
    std::atomic<std::uint64_t> baseFrame_{0};
    std::atomic<std::uint64_t> dspLatencyFrames_{0};
    std::atomic<bool> decoderEof_{false};
    std::atomic<bool> playbackFinished_{false};
    std::atomic<bool> unexpectedDeviceStop_{false};

    ma_device device_{};
    bool deviceInitialized_ = false; // guarded by stateMutex_
    bool engineFailed_ = false;       // guarded by stateMutex_
    bool loaded_ = false;             // guarded by stateMutex_
    bool playing_ = false;            // guarded by stateMutex_
    bool ended_ = false;              // guarded by stateMutex_
    bool loopActive_ = false;         // guarded by stateMutex_
    double loopStart_ = 0.0;          // guarded by stateMutex_
    double loopEnd_ = 0.0;            // guarded by stateMutex_
    double duration_ = 0.0;           // guarded by stateMutex_
    std::uint64_t totalFrames_ = 0;    // guarded by stateMutex_
    double volume_ = 1.0;             // guarded by stateMutex_
    double rate_ = 1.0;               // guarded by stateMutex_
    double pitch_ = 0.0;              // guarded by stateMutex_
    std::optional<std::int64_t> activeLoadId_; // guarded by stateMutex_
    std::mutex stateMutex_;

    std::mutex decoderMutex_;
    std::condition_variable decoderCv_;
    std::deque<std::unique_ptr<DecoderTask>> decoderTasks_;
    std::atomic<bool> decoderStopping_{false};
    std::thread decoderThread_;

    std::mutex outputMutex_;
    std::condition_variable outputCv_;
    std::deque<Json> outputQueue_;
    bool outputStopping_ = false;
    std::thread outputThread_;

    std::atomic<bool> tickStopping_{false};
    std::thread tickThread_;
    std::atomic<bool> shutdownStarted_{false};
};
} // namespace

int main() {
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
    AudioEngine audio;
    return audio.run();
}
