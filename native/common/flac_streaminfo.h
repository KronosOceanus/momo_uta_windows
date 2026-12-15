#pragma once

#include <array>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <optional>

namespace flac_streaminfo {

struct Info {
    std::uint32_t sample_rate = 0;
    std::uint64_t total_samples = 0;
};

inline std::optional<Info> read(const std::filesystem::path& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) return std::nullopt;

    std::array<unsigned char, 10> prefix{};
    input.read(reinterpret_cast<char*>(prefix.data()), 3);
    if (!input) return std::nullopt;
    input.clear();
    input.seekg(0, std::ios::beg);

    if (prefix[0] == 'I' && prefix[1] == 'D' && prefix[2] == '3') {
        input.read(reinterpret_cast<char*>(prefix.data()), static_cast<std::streamsize>(prefix.size()));
        if (!input || prefix[3] == 0xff || prefix[4] == 0xff) return std::nullopt;
        std::uint32_t tag_size = 0;
        for (std::size_t index = 6; index < 10; ++index) {
            if (prefix[index] & 0x80) return std::nullopt;
            tag_size = (tag_size << 7) | prefix[index];
        }
        const std::uint64_t footer = prefix[3] == 4 && (prefix[5] & 0x10) ? 10 : 0;
        input.seekg(static_cast<std::streamoff>(10ULL + tag_size + footer), std::ios::beg);
        if (!input) return std::nullopt;
    }

    std::array<unsigned char, 4> signature{};
    input.read(reinterpret_cast<char*>(signature.data()), static_cast<std::streamsize>(signature.size()));
    if (!input || signature != std::array<unsigned char, 4>{'f', 'L', 'a', 'C'})
        return std::nullopt;

    std::array<unsigned char, 4> block_header{};
    input.read(reinterpret_cast<char*>(block_header.data()), static_cast<std::streamsize>(block_header.size()));
    if (!input || (block_header[0] & 0x7f) != 0) return std::nullopt;
    const std::uint32_t block_size = (static_cast<std::uint32_t>(block_header[1]) << 16) |
                                     (static_cast<std::uint32_t>(block_header[2]) << 8) |
                                     static_cast<std::uint32_t>(block_header[3]);
    if (block_size != 34) return std::nullopt;

    std::array<unsigned char, 34> stream_info{};
    input.read(reinterpret_cast<char*>(stream_info.data()), static_cast<std::streamsize>(stream_info.size()));
    if (!input) return std::nullopt;
    std::uint64_t packed = 0;
    for (std::size_t index = 10; index < 18; ++index)
        packed = (packed << 8) | stream_info[index];

    const auto sample_rate = static_cast<std::uint32_t>(packed >> 44);
    const auto total_samples = packed & ((std::uint64_t{1} << 36) - 1);
    if (sample_rate == 0 || total_samples == 0) return std::nullopt;
    return Info{sample_rate, total_samples};
}

} // namespace flac_streaminfo
