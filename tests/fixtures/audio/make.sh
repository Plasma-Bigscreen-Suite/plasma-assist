#!/bin/sh
# Makes the speech fixtures: synthetic speech, never a recording of anyone.
#
# Each WAV is 0.4 s of silence, one sentence spoken by Flite's "kal16" voice (the CMU Kal diphone
# voice that ships with Flite, under Flite's BSD-style licence, which puts no restriction on its
# output), then 0.6 s of silence; 16 kHz, mono, signed 16-bit. Made on 2026-12-05 with ffmpeg 6.1.1
# (Ubuntu 24.04, built with libflite 2.2):
#
#   wake-command.wav  "okay nabu, turn on the lights"   (the wake word and a command in one breath)
#   command.wav       "turn on the lights"              (a command alone: must not wake)
#
#   tests/fixtures/audio/make.sh        (needs an ffmpeg built with --enable-libflite)
set -eu
cd "$(dirname "$0")"
say() { # file text
    ffmpeg -hide_banner -loglevel error -y \
        -f lavfi -i "anullsrc=r=16000:cl=mono:d=0.4" \
        -f lavfi -i "flite=voice=kal16:text='$2'" \
        -f lavfi -i "anullsrc=r=16000:cl=mono:d=0.6" \
        -filter_complex "[1]aresample=16000,aformat=sample_fmts=s16:channel_layouts=mono[s];[0][s][2]concat=n=3:v=0:a=1" \
        -ac 1 -ar 16000 -c:a pcm_s16le -bitexact "$1"
}
say wake-command.wav "okay nabu, turn on the lights"
say command.wav "turn on the lights"
