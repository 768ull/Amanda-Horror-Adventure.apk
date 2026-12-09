#!/usr/bin/env python3
"""Replace the game's music AudioClips with the supplied OGG and rebuild the APK.

The original Unity project source is not present in this repository. This script
patches the serialized Unity data inside the existing release APK, preserving
all other APK entries and re-signing is handled by the workflow.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import tempfile
import zipfile
from pathlib import Path

import UnityPy
from mutagen.oggvorbis import OggVorbis

TARGET_CLIPS = {"Muzika", "mus_School_01"}
UNITY_DATA_PATH = "assets/bin/Data/data.unity3d"


def fail(message: str) -> None:
    raise SystemExit(f"ERROR: {message}")


def get_clip_objects(environment):
    found = {}
    for obj in environment.objects:
        if obj.type.name != "AudioClip":
            continue
        try:
            clip = obj.parse_as_object()
            name = getattr(clip, "m_Name", "")
            if name in TARGET_CLIPS:
                if name in found:
                    fail(f"More than one AudioClip named {name!r}; refusing an ambiguous patch.")
                found[name] = (obj, clip)
        except Exception as exc:
            print(f"WARNING: Could not parse AudioClip path_id={obj.path_id}: {exc}")
    missing = TARGET_CLIPS - set(found)
    if missing:
        fail("Expected music AudioClip(s) not found: " + ", ".join(sorted(missing)))
    return found


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apk", required=True, type=Path)
    parser.add_argument("--audio", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    if not args.apk.is_file() or not args.audio.is_file():
        fail("APK or replacement audio file does not exist.")
    ogg_bytes = args.audio.read_bytes()
    if not ogg_bytes.startswith(b"OggS"):
        fail("Replacement audio is not an OGG container.")
    audio_info = OggVorbis(str(args.audio))
    duration = float(audio_info.info.length)
    sample_rate = int(audio_info.info.sample_rate)
    channels = int(audio_info.info.channels)
    if duration <= 0 or sample_rate <= 0 or channels <= 0:
        fail("Could not determine valid audio metadata.")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="amanda-unity-patch-") as tmp:
        tmpdir = Path(tmp)
        unity_data = tmpdir / "data.unity3d"
        with zipfile.ZipFile(args.apk, "r") as source:
            bad = source.testzip()
            if bad:
                fail(f"Original APK ZIP integrity check failed at {bad}")
            try:
                raw = source.read(UNITY_DATA_PATH)
            except KeyError:
                fail(f"Original APK is missing {UNITY_DATA_PATH}")
        unity_data.write_bytes(raw)

        environment = UnityPy.load(str(unity_data))
        file_obj = getattr(environment, "file", None)
        if file_obj is None or not hasattr(file_obj, "save"):
            fail("UnityPy did not load data.unity3d as one editable Unity file.")

        clips = get_clip_objects(environment)
        print(f"UnityPy version: {getattr(UnityPy, '__version__', 'unknown')}")
        print(f"Unity file type: {type(file_obj).__name__}")
        print(f"Replacement OGG: {len(ogg_bytes)} bytes, {duration:.3f}s, {sample_rate}Hz, {channels} channel(s)")
        patched = []
        for name in sorted(TARGET_CLIPS):
            obj, clip = clips[name]
            old = {
                "name": name,
                "path_id": obj.path_id,
                "length_seconds": float(getattr(clip, "m_Length", 0) or 0),
                "channels": getattr(clip, "m_Channels", None),
                "frequency": getattr(clip, "m_Frequency", None),
                "compression_format": int(getattr(clip, "m_CompressionFormat", 1)),
                "old_external_size": int(getattr(getattr(clip, "m_Resource", None), "m_Size", 0) or 0),
            }

            # The OGG is stored inline in AudioClip.m_AudioData. Clear its old
            # external-resource pointer so Unity cannot read the old song.
            resource = getattr(clip, "m_Resource", None)
            if resource is None:
                fail(f"AudioClip {name!r} has no streamed-resource structure.")
            resource.m_Source = ""
            resource.m_Offset = 0
            resource.m_Size = 0

            clip.m_AudioData = ogg_bytes
            clip.m_Length = duration
            clip.m_Frequency = sample_rate
            clip.m_Channels = channels
            # OGG Vorbis is Unity AudioCompressionFormat.Vorbis (1), matching
            # the format already used by this game's music clips.
            clip.m_CompressionFormat = 1
            # Keep the existing load mode unless the original clip was set to
            # stream from its external resource; inline audio uses compressed memory.
            if getattr(clip, "m_LoadType", None) == 2:
                clip.m_LoadType = 1

            obj.patch(clip)
            patched.append({**old, "new_length_seconds": duration, "new_audio_bytes": len(ogg_bytes)})

        rebuilt_unity = file_obj.save(packer="original")
        if not isinstance(rebuilt_unity, (bytes, bytearray)) or len(rebuilt_unity) < 1024:
            fail("UnityPy returned an invalid serialized data file.")
        check_env = UnityPy.load(bytes(rebuilt_unity))
        check_clips = get_clip_objects(check_env)
        for name in TARGET_CLIPS:
            check = check_clips[name][1]
            if bytes(getattr(check, "m_AudioData", b"") or b"") != ogg_bytes:
                fail(f"Post-save validation failed: {name} does not contain the replacement OGG.")
            resource = getattr(check, "m_Resource", None)
            if resource is None or int(getattr(resource, "m_Size", 0) or 0) != 0:
                fail(f"Post-save validation failed: {name} still points to an external audio resource.")
            if abs(float(check.m_Length) - duration) > 0.05:
                fail(f"Post-save validation failed: {name} duration was not updated.")

        # Rebuild the APK ZIP with only data.unity3d changed. Original signature
        # entries are intentionally not copied: apksigner creates a fresh Debug
        # signature after zipalign in the GitHub Actions workflow.
        with zipfile.ZipFile(args.apk, "r") as source, zipfile.ZipFile(args.output, "w") as target:
            for info in source.infolist():
                data = rebuilt_unity if info.filename == UNITY_DATA_PATH else source.read(info.filename)
                target.writestr(info, data)

    with zipfile.ZipFile(args.output, "r") as result:
        bad = result.testzip()
        if bad:
            fail(f"Rebuilt APK ZIP integrity check failed at {bad}")
        final_names = set(result.namelist())
        if UNITY_DATA_PATH not in final_names:
            fail("Rebuilt APK is missing Unity data.")
    report = {
        "input_apk": args.apk.name,
        "output_apk": args.output.name,
        "modified_unity_file": UNITY_DATA_PATH,
        "replacement_audio": args.audio.name,
        "replacement_audio_sha256": __import__("hashlib").sha256(ogg_bytes).hexdigest(),
        "replacement_audio_bytes": len(ogg_bytes),
        "replacement_duration_seconds": round(duration, 3),
        "replacement_sample_rate": sample_rate,
        "replacement_channels": channels,
        "clips_replaced": patched,
        "unity_data_original_bytes": len(raw),
        "unity_data_modified_bytes": len(rebuilt_unity),
        "apk_unsigned_bytes": args.output.stat().st_size,
    }
    report_path = args.output.with_suffix(".report.json")
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
