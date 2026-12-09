#!/usr/bin/env bash
# Build the minimal FFmpeg that ships with momo uta on Windows.
#
# Why a self-built binary instead of a vendor build: a static GPL build that links
# x264/x265/gnutls/... obliges us to publish the corresponding source of FFmpeg
# *and* of every linked library. This configure enables no external library at all,
# so the complete corresponding source is exactly:
#
#   https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz   (unmodified upstream tarball)
#   this script (configure flags + build steps)
#
# Build it inside MSYS2 (MINGW64) on Windows, or in CI.
set -euo pipefail

FFMPEG_VERSION="${FFMPEG_VERSION:-9.1}"
FFMPEG_URL="${FFMPEG_URL:-https://ffmpeg.org/releases/ffmpeg-${FFMPEG_VERSION}.tar.xz}"
FFMPEG_SHA256="${FFMPEG_SHA256:-1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433}"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SRC_DIR="${SRC_DIR:-$ROOT/build/ffmpeg-src}"
OUT_DIR="${OUT_DIR:-$ROOT/build/ffmpeg-minimal}"
ARCHIVE="$SRC_DIR/ffmpeg-${FFMPEG_VERSION}.tar.xz"
TARBALL_DIR="$SRC_DIR/ffmpeg-${FFMPEG_VERSION}"

# Only what momo uta actually calls:
#   playback  ffmpeg -ss T -i SRC -map 0:a:0 -vn -ac 2 -ar 48000 -c:a pcm_f32le -f f32le pipe:1
#   probe     ffmpeg -i SRC -map 0:a:0 -frames:a 1 -f null NUL
#   waveform  ffmpeg -i SRC -ac 1 -ar 8000 -f s16le -
#   vocals    ffmpeg -i SRC -ac 1 -ar 16000 OUT.wav
CONFIGURE=(
  --prefix="$OUT_DIR/prefix"
  --target-os=mingw32
  --arch=x86_64
  --enable-gpl
  --enable-version3
  --disable-shared
  --enable-static
  --disable-everything
  --disable-autodetect
  --disable-network
  --disable-doc
  --disable-debug
  --disable-avdevice
  --disable-postproc
  --enable-swresample
  --enable-protocol=file,pipe
  --enable-demuxer=aac,flac,mov,mp3,ogg,wav
  --enable-parser=aac,aac_latm,flac,mpegaudio,opus,vorbis
  --enable-decoder=aac,alac,flac,mp3,mp3float,opus,pcm_f32le,pcm_s16be,pcm_s16le,pcm_s24be,pcm_s24le,pcm_s32le,pcm_u8,vorbis
  --enable-filter=aformat,anull,aresample
  --enable-encoder=pcm_f32le,pcm_s16le
  --enable-muxer=f32le,null,s16le,wav
  --enable-bsf=aac_adtstoasc
)

mkdir -p "$SRC_DIR" "$OUT_DIR"

if [ ! -f "$ARCHIVE" ]; then
  echo "downloading $FFMPEG_URL"
  curl -L --fail --silent --show-error -o "$ARCHIVE" "$FFMPEG_URL"
fi
echo "$FFMPEG_SHA256  $ARCHIVE" | sha256sum -c -

rm -rf "$TARBALL_DIR"
tar -xJf "$ARCHIVE" -C "$SRC_DIR"

pushd "$TARBALL_DIR" >/dev/null
./configure "${CONFIGURE[@]}"
make -j"$(nproc)"
make install
popd >/dev/null

cp "$OUT_DIR/prefix/bin/ffmpeg.exe" "$OUT_DIR/ffmpeg.exe"

{
  echo "momo uta minimal FFmpeg build"
  echo "version: $FFMPEG_VERSION"
  echo "source tarball: $FFMPEG_URL"
  echo "source sha256: $FFMPEG_SHA256"
  echo "build script: packaging/ffmpeg/build-minimal.sh"
  echo "corresponding source: ffmpeg-${FFMPEG_VERSION}.tar.xz (unmodified upstream) + the build script above"
  echo ""
  "$OUT_DIR/ffmpeg.exe" -hide_banner -version
} > "$OUT_DIR/ffmpeg-buildconf.txt"

echo "built $OUT_DIR/ffmpeg.exe"
