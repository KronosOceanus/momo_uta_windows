cmake_minimum_required(VERSION 3.24)
project(momo_audio_win LANGUAGES C CXX)

cmake_policy(SET CMP0091 NEW)
set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")

include(FetchContent)
set(MINIAUDIO_BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
set(MINIAUDIO_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(MINIAUDIO_BUILD_TOOLS OFF CACHE BOOL "" FORCE)
set(MINIAUDIO_NO_EXTRA_NODES ON CACHE BOOL "" FORCE)

# Pin exact upstream commits so clean builds are reproducible.
FetchContent_Declare(
    miniaudio
    GIT_REPOSITORY https://github.com/mackron/miniaudio.git
    GIT_TAG f40cf03f80cdb7e741d43e53b7e706e8c1394bcf
    GIT_SHALLOW FALSE
)
FetchContent_Declare(
    nlohmann_json
    GIT_REPOSITORY https://github.com/nlohmann/json.git
    GIT_TAG 9cca280a4d0ccf0c08f47a99aa71d1b0e52f8d03
    GIT_SHALLOW FALSE
)
FetchContent_Declare(
    soundtouch
    GIT_REPOSITORY https://codeberg.org/soundtouch/soundtouch.git
    GIT_TAG e83424d5928ab8513d2d082779c275765dee31b9
    GIT_SHALLOW FALSE
)
set(SOUNDSTRETCH OFF CACHE BOOL "" FORCE)
set(SOUNDTOUCH_DLL OFF CACHE BOOL "" FORCE)
set(INTEGER_SAMPLES OFF CACHE BOOL "" FORCE)
set(OPENMP OFF CACHE BOOL "" FORCE)
FetchContent_MakeAvailable(miniaudio nlohmann_json soundtouch)

add_executable(momo-audio main.cpp)
target_compile_features(momo-audio PRIVATE cxx_std_17)
target_link_libraries(momo-audio PRIVATE miniaudio nlohmann_json::nlohmann_json SoundTouch
    mfplat mfreadwrite mfuuid ole32 oleaut32 propsys)

# One-shot Media Foundation decoder/probe helper; keep it separate from the live player.
add_executable(momo-media "${PROJECT_SOURCE_DIR}/../momo-media-win/main.cpp")
target_compile_features(momo-media PRIVATE cxx_std_17)
target_link_libraries(momo-media PRIVATE miniaudio nlohmann_json::nlohmann_json
    mfplat mfreadwrite mfuuid ole32 oleaut32 propsys)

if(MSVC)
    target_compile_options(momo-audio PRIVATE /W4 /permissive- /EHsc)
    target_compile_options(momo-media PRIVATE /W4 /permissive- /EHsc)
    target_sources(momo-audio PRIVATE "${PROJECT_SOURCE_DIR}/../../packaging/windows.manifest")
    target_sources(momo-media PRIVATE "${PROJECT_SOURCE_DIR}/../../packaging/windows.manifest")
endif()
if(NOT DEFINED MOMO_AUDIO_OUTPUT_DIR)
    set(MOMO_AUDIO_OUTPUT_DIR "${PROJECT_SOURCE_DIR}/../../dist/native")
endif()
set_target_properties(momo-audio momo-media PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${MOMO_AUDIO_OUTPUT_DIR}")
foreach(config DEBUG RELEASE RELWITHDEBINFO MINSIZEREL)
    set_target_properties(momo-audio momo-media PROPERTIES
        "RUNTIME_OUTPUT_DIRECTORY_${config}" "${MOMO_AUDIO_OUTPUT_DIR}"
    )
endforeach()
