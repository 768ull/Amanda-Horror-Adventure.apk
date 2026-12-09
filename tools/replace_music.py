#!/usr/bin/env python3
"""Replace one referenced Unity soundtrack in the standalone Amanda APK."""
from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

import UnityPy
from mutagen.oggvorbis import OggVorbis

UNITY_DATA_PATH = "assets/bin/Data/data.unity3d"
EXPECTED_PACKAGE = "com.rkgame.amandahorror"


def fail(message: str) -> None:
    raise SystemExit(f"ERROR: {message}")


def get_target(environment, path_id: int):
    matches = [
        obj for obj in environment.objects
        if obj.type.name == "AudioClip" and int(obj.path_id) == path_id
    ]
    if len(matches) != 1:
        fail(f"Expected exactly one AudioClip with path ID {path_id}; found {len(matches)}.")
    return matches[0]


def clip_path_id(audio_source) -> int | None:
    for key in ("m_audioClip", "m_AudioClip", "clip"):
        ref = getattr(audio_source, key, None)
        if ref is not None:
            value = getattr(ref, "path_id", None)
            if value:
                return int(value)
    return None


def is_signature_file(name: str) -> bool:
    path = PurePosixPath(name)
    if path.parts and path.parts[0].upper() == "META-INF":
        upper = path.name.upper()
        return upper == "MANIFEST.MF" or upper.endswith((".SF", ".RSA", ".DSA", ".EC"))
    return False


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apk", required=True, type=Path)
    parser.add_argument("--audio", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--target-path-id", required=True, type=int)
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
        names = set(source.namelist())
        if "AndroidManifest.xml" not in names or UNITY_DATA_PATH not in names:
            fail("Input is not the expected Unity Android APK.")
        unity_original = source.read(UNITY_DATA_PATH)

    with tempfile.TemporaryDirectory(prefix="amanda-unity-patch-") as temp:
        temp_file = Path(temp) / "data.unity3d"
        temp_file.write_bytes(unity_original)
        environment = UnityPy.load(str(temp_file))
        bundle = getattr(environment, "file", None)
        if bundle is None or not hasattr(bundle, "save"):
            fail("UnityPy could not load data.unity3d as an editable Unity bundle.")

        obj = get_target(environment, args.target_path_id)
        clip = obj.parse_as_object()
        resource_source = str(clip.m_Resource.m_Source or "")
        if not resource_source or Path(resource_source).name != resource_source:
            fail(f"Unexpected external resource filename: {resource_source!r}")
        resource_path = f"assets/bin/Data/{resource_source}"

        with zipfile.ZipFile(args.apk, "r") as source:
            if resource_path not in source.namelist():
                fail(f"AudioClip refers to missing resource file: {resource_path}")
            resource_original = source.read(resource_path)

        new_offset = len(resource_original)
        resource_updated = resource_original + ogg
        old = {
            "name": clip.m_Name,
            "path_id": obj.path_id,
            "length_seconds": float(clip.m_Length),
            "channels": int(clip.m_Channels),
            "frequency": int(clip.m_Frequency),
            "compression_format": int(clip.m_CompressionFormat),
            "old_resource_source": resource_source,
            "old_resource_offset": int(clip.m_Resource.m_Offset),
            "old_resource_size": int(clip.m_Resource.m_Size),
        }

        clip.m_AudioData = b""
        clip.m_Resource.m_Source = resource_source
        clip.m_Resource.m_Offset = new_offset
        clip.m_Resource.m_Size = len(ogg)
        clip.m_Length = duration
        clip.m_Frequency = sample_rate
        clip.m_Channels = channels
        clip.m_CompressionFormat = 1  # Unity AudioCompressionFormat.Vorbis
        obj.patch(clip)

        # Reuse the single soundtrack AudioSource already present in the Game
        # scene. Do not create a second player: keep one continuous track across
        # cassette selection and TV playback.
        music_sources = []
        for candidate in environment.objects:
            if candidate.type.name != "AudioSource":
                continue
            source = candidate.parse_as_object()
            if clip_path_id(source) == args.target_path_id:
                music_sources.append((candidate, source))
        if len(music_sources) != 1:
            fail(
                "Expected exactly one AudioSource for the soundtrack clip "
                f"{args.target_path_id}; found {len(music_sources)}."
            )
        music_source_obj, music_source = music_sources[0]
        music_source_before = {
            "loop": bool(getattr(music_source, "Loop", False)),
            "play_on_awake": bool(getattr(music_source, "m_PlayOnAwake", False)),
            "game_object_path_id": getattr(
                getattr(music_source, "m_GameObject", None), "path_id", None
            ),
        }
        music_source.Loop = True
        music_source.m_PlayOnAwake = True
        music_source_obj.patch(music_source)

        unity_updated = bundle.save(packer="original")
        if not isinstance(unity_updated, (bytes, bytearray)) or len(unity_updated) < 1024:
            fail("UnityPy returned invalid serialized bundle data.")

        check_env = UnityPy.load(bytes(unity_updated))
        check_obj = get_target(check_env, args.target_path_id)
        check = check_obj.parse_as_object()
        if bytes(check.m_AudioData or b"") != b"":
            fail("Validation failed: target clip unexpectedly contains inline audio.")
        if check.m_Resource.m_Source != resource_source:
            fail("Validation failed: external resource source changed unexpectedly.")
        if int(check.m_Resource.m_Offset) != new_offset:
            fail("Validation failed: external resource offset was not persisted.")
        if int(check.m_Resource.m_Size) != len(ogg):
            fail("Validation failed: external resource size was not persisted.")
        if abs(float(check.m_Length) - duration) > 0.05:
            fail("Validation failed: clip duration was not updated.")

        check_sources = []
        for candidate in check_env.objects:
            if candidate.type.name != "AudioSource":
                continue
            source = candidate.parse_as_object()
            if clip_path_id(source) == args.target_path_id:
                check_sources.append(source)
        if len(check_sources) != 1:
            fail("Validation failed: soundtrack must have exactly one AudioSource.")
        if not bool(getattr(check_sources[0], "Loop", False)):
            fail("Validation failed: soundtrack AudioSource is not set to loop.")
        if not bool(getattr(check_sources[0], "m_PlayOnAwake", False)):
            fail("Validation failed: soundtrack AudioSource is not set to Play On Awake.")

        if resource_updated[new_offset:new_offset + len(ogg)] != ogg:
            fail("Validation failed: appended resource bytes do not match source OGG.")

        args.output.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(args.apk, "r") as source, zipfile.ZipFile(args.output, "w") as target:
            for entry in source.infolist():
                if is_signature_file(entry.filename):
                    continue
                if entry.filename == UNITY_DATA_PATH:
                    data = bytes(unity_updated)
                elif entry.filename == resource_path:
                    data = resource_updated
                else:
                    data = source.read(entry.filename)
                target.writestr(entry, data)

    with zipfile.ZipFile(args.output, "r") as result:
        bad = result.testzip()
        if bad:
            fail(f"Rebuilt APK ZIP integrity error at {bad}")
        verify_unity = UnityPy.load(result.read(UNITY_DATA_PATH))
        verify_clip = get_target(verify_unity, args.target_path_id).parse_as_object()
        verify_resource = result.read(resource_path)
        start = int(verify_clip.m_Resource.m_Offset)
        size = int(verify_clip.m_Resource.m_Size)
        if verify_resource[start:start + size] != ogg:
            fail("Final APK validation failed: soundtrack stream differs from replacement OGG.")
        if any(is_signature_file(n) for n in result.namelist()):
            fail("Old APK signing metadata remains in the rebuilt archive.")

    report = {
        "input_apk": args.apk.name,
        "output_apk": args.output.name,
        "expected_package": EXPECTED_PACKAGE,
        "modified_clip": clip.m_Name,
        "modified_clip_path_id": args.target_path_id,
        "modified_unity_file": UNITY_DATA_PATH,
        "modified_resource_file": resource_path,
        "replacement_audio": args.audio.name,
        "replacement_audio_sha256": hashlib.sha256(ogg).hexdigest(),
        "replacement_audio_bytes": len(ogg),
        "replacement_duration_seconds": round(duration, 3),
        "replacement_sample_rate": sample_rate,
        "replacement_channels": channels,
        "clip_before": old,
        "music_source_before": music_source_before,
        "music_source_after": {
            "loop": bool(getattr(check_sources[0], "Loop", False)),
            "play_on_awake": bool(getattr(check_sources[0], "m_PlayOnAwake", False)),
            "game_object_path_id": getattr(
                getattr(check_sources[0], "m_GameObject", None), "path_id", None
            ),
            "count_for_replaced_clip": len(check_sources),
        },
        "clip_after": {
            "resource_source": resource_source,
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
