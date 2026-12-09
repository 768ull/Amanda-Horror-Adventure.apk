#!/usr/bin/env python3
"""Replace Amanda's primary Unity soundtrack using the game's external resource stream."""
from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
import zipfile
from pathlib import Path

import UnityPy
from mutagen.oggvorbis import OggVorbis

TARGET_CLIP = "Muzika"
UNITY_DATA_PATH = "assets/bin/Data/data.unity3d"
UNITY_RESOURCE_PATH = "assets/bin/Data/sharedassets0.resource"


def fail(message: str) -> None:
    raise SystemExit(f"ERROR: {message}")


def get_target(environment):
    matches = []
    for obj in environment.objects:
        if obj.type.name == "AudioClip" and obj.peek_name() == TARGET_CLIP:
            matches.append(obj)
    if len(matches) != 1:
        fail(f"Expected exactly one AudioClip named {TARGET_CLIP!r}; found {len(matches)}.")
    return matches[0]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apk", required=True, type=Path)
    parser.add_argument("--audio", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    if not args.apk.is_file() or not args.audio.is_file():
        fail("APK or replacement audio file does not exist.")
    ogg = args.audio.read_bytes()
    if not ogg.startswith(b"OggS"):
        fail("Replacement audio is not an OGG container.")
    info = OggVorbis(str(args.audio))
    duration = float(info.info.length)
    sample_rate = int(info.info.sample_rate)
    channels = int(info.info.channels)
    if duration <= 0 or sample_rate <= 0 or channels <= 0:
        fail("Could not determine valid OGG metadata.")

    with zipfile.ZipFile(args.apk, "r") as source:
        bad = source.testzip()
        if bad:
            fail(f"Original APK ZIP integrity error at {bad}")
        try:
            unity_original = source.read(UNITY_DATA_PATH)
            resource_original = source.read(UNITY_RESOURCE_PATH)
        except KeyError as exc:
            fail(f"Missing Unity data/resource file inside APK: {exc}")

    # Append the replacement OGG. Existing offsets remain valid; the new stream
    # starts at the previous end of sharedassets0.resource.
    new_offset = len(resource_original)
    resource_updated = resource_original + ogg

    with tempfile.TemporaryDirectory(prefix="amanda-unity-patch-") as temp:
        temp_file = Path(temp) / "data.unity3d"
        temp_file.write_bytes(unity_original)
        environment = UnityPy.load(str(temp_file))
        bundle = getattr(environment, "file", None)
        if bundle is None or not hasattr(bundle, "save"):
            fail("UnityPy could not load data.unity3d as an editable Unity bundle.")

        obj = get_target(environment)
        clip = obj.parse_as_object()
        old = {
            "name": clip.m_Name,
            "path_id": obj.path_id,
            "length_seconds": float(clip.m_Length),
            "channels": int(clip.m_Channels),
            "frequency": int(clip.m_Frequency),
            "compression_format": int(clip.m_CompressionFormat),
            "old_resource_source": clip.m_Resource.m_Source,
            "old_resource_offset": int(clip.m_Resource.m_Offset),
            "old_resource_size": int(clip.m_Resource.m_Size),
        }

        clip.m_AudioData = b""
        clip.m_Resource.m_Source = "sharedassets0.resource"
        clip.m_Resource.m_Offset = new_offset
        clip.m_Resource.m_Size = len(ogg)
        clip.m_Length = duration
        clip.m_Frequency = sample_rate
        clip.m_Channels = channels
        clip.m_CompressionFormat = 1  # Unity AudioCompressionFormat.Vorbis
        obj.patch(clip)

        unity_updated = bundle.save(packer="original")
        if not isinstance(unity_updated, (bytes, bytearray)) or len(unity_updated) < 1024:
            fail("UnityPy returned invalid serialized bundle data.")

        # Re-open the edited bundle to verify that the stream reference was
        # actually persisted before writing a new APK.
        check_env = UnityPy.load(bytes(unity_updated))
        check_obj = get_target(check_env)
        check = check_obj.parse_as_object()
        if bytes(check.m_AudioData or b"") != b"":
            fail("Validation failed: target clip unexpectedly contains inline audio.")
        if check.m_Resource.m_Source != "sharedassets0.resource":
            fail(f"Validation failed: unexpected external resource source {check.m_Resource.m_Source!r}.")
        if int(check.m_Resource.m_Offset) != new_offset:
            fail(f"Validation failed: resource offset is {check.m_Resource.m_Offset}, expected {new_offset}.")
        if int(check.m_Resource.m_Size) != len(ogg):
            fail(f"Validation failed: resource size is {check.m_Resource.m_Size}, expected {len(ogg)}.")
        if abs(float(check.m_Length) - duration) > 0.05:
            fail("Validation failed: clip duration was not updated.")
        if resource_updated[new_offset:new_offset + len(ogg)] != ogg:
            fail("Validation failed: appended resource bytes do not match source OGG.")

        args.output.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(args.apk, "r") as source, zipfile.ZipFile(args.output, "w") as target:
            for entry in source.infolist():
                if entry.filename == UNITY_DATA_PATH:
                    data = bytes(unity_updated)
                elif entry.filename == UNITY_RESOURCE_PATH:
                    data = resource_updated
                else:
                    data = source.read(entry.filename)
                target.writestr(entry, data)

    with zipfile.ZipFile(args.output, "r") as result:
        bad = result.testzip()
        if bad:
            fail(f"Rebuilt APK ZIP integrity error at {bad}")
        verify_unity = UnityPy.load(result.read(UNITY_DATA_PATH))
        verify_clip = get_target(verify_unity).parse_as_object()
        verify_resource = result.read(UNITY_RESOURCE_PATH)
        if verify_resource[int(verify_clip.m_Resource.m_Offset):int(verify_clip.m_Resource.m_Offset) + int(verify_clip.m_Resource.m_Size)] != ogg:
            fail("Final APK validation failed: soundtrack stream differs from the replacement OGG.")

    report = {
        "input_apk": args.apk.name,
        "output_apk": args.output.name,
        "modified_clip": TARGET_CLIP,
        "modified_unity_file": UNITY_DATA_PATH,
        "modified_resource_file": UNITY_RESOURCE_PATH,
        "replacement_audio": args.audio.name,
        "replacement_audio_sha256": hashlib.sha256(ogg).hexdigest(),
        "replacement_audio_bytes": len(ogg),
        "replacement_duration_seconds": round(duration, 3),
        "replacement_sample_rate": sample_rate,
        "replacement_channels": channels,
        "clip_before": old,
        "clip_after": {
            "resource_source": "sharedassets0.resource",
            "resource_offset": new_offset,
            "resource_size": len(ogg),
            "length_seconds": round(duration, 3),
            "channels": channels,
            "frequency": sample_rate,
            "compression_format": 1,
        },
        "resource_size_before": len(resource_original),
        "resource_size_after": len(resource_updated),
        "unity_bundle_size_before": len(unity_original),
        "unity_bundle_size_after": len(unity_updated),
        "apk_unsigned_bytes": args.output.stat().st_size,
        "validation": "passed",
    }
    report_path = args.output.with_suffix(".report.json")
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
