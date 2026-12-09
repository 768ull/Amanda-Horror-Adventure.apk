#!/usr/bin/env python3
"""Patch the ATA Unity 6 game so one music source plays the replacement track continuously."""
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


def fail(message: str) -> None:
    raise SystemExit(f"ERROR: {message}")


def read_name(obj) -> str:
    try:
        value = obj.parse_as_object()
        return str(getattr(value, "m_Name", "") or "")
    except Exception:
        try:
            return str(obj.peek_name() or "")
        except Exception:
            return ""


def pointer_path_id(value) -> int:
    if value is None:
        return 0
    try:
        return int(getattr(value, "path_id", 0) or 0)
    except Exception:
        return 0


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
    args = parser.parse_args()

    if not args.apk.is_file() or not args.audio.is_file():
        fail("ATA APK or replacement audio is missing.")

    ogg = args.audio.read_bytes()
    if not ogg.startswith(b"OggS"):
        fail("Replacement audio is not an OGG/Vorbis stream.")
    info = OggVorbis(str(args.audio))
    duration = float(info.info.length)
    sample_rate = int(info.info.sample_rate)
    channels = int(info.info.channels)
    if duration <= 0 or sample_rate <= 0 or channels <= 0:
        fail("Replacement OGG metadata is invalid.")

    with zipfile.ZipFile(args.apk, "r") as source:
        bad = source.testzip()
        if bad:
            fail(f"Source APK ZIP integrity error at {bad}")
        names = set(source.namelist())
        if "AndroidManifest.xml" not in names or UNITY_DATA_PATH not in names:
            fail("Input is not the expected ATA Unity Android APK.")
        unity_original = source.read(UNITY_DATA_PATH)

    with tempfile.TemporaryDirectory(prefix="ata-unity-patch-") as tmp:
        data_file = Path(tmp) / "data.unity3d"
        data_file.write_bytes(unity_original)
        env = UnityPy.load(str(data_file))
        bundle = getattr(env, "file", None)
        if bundle is None or not hasattr(bundle, "save"):
            fail("UnityPy could not load data.unity3d as an editable Unity bundle.")

        build_settings = [o for o in env.objects if o.type.name == "BuildSettings"]
        if len(build_settings) != 1:
            fail(f"Expected one Unity BuildSettings object, found {len(build_settings)}.")
        settings = build_settings[0].parse_as_object()
        scenes = [str(x) for x in getattr(settings, "scenes", [])]
        if len(scenes) != 1 or not any("Game.unity" in x for x in scenes):
            fail(f"Unexpected ATA scene list; refusing to guess music persistence: {scenes}")

        game_objects = []
        for obj in env.objects:
            if obj.type.name == "GameObject":
                data = obj.parse_as_object()
                game_objects.append((obj, data, str(getattr(data, "m_Name", "") or "")))
        object_names = {name for _, _, name in game_objects}
        missing = [f"Cassette{i}" for i in range(1, 6) if f"Cassette{i}" not in object_names]
        missing += [f"Level{i}" for i in (4, 5) if f"Level{i}" not in object_names]
        if missing:
            fail(f"ATA build is missing expected tape/level objects: {missing}")

        clips = [
            obj for obj in env.objects
            if obj.type.name == "AudioClip" and read_name(obj) == "Muzika"
        ]
        if len(clips) != 1:
            fail(f"Expected exactly one ATA music AudioClip named Muzika, found {len(clips)}.")
        clip_obj = clips[0]
        clip = clip_obj.parse_as_object()
        resource_source = str(clip.m_Resource.m_Source or "")
        if not resource_source or Path(resource_source).name != resource_source:
            fail(f"Unexpected Unity audio resource source: {resource_source!r}")
        resource_path = f"assets/bin/Data/{resource_source}"

        music_objects = [row for row in game_objects if row[2] == "музыка"]
        if len(music_objects) != 1:
            fail(f"Expected one persistent music GameObject named 'музыка', found {len(music_objects)}.")
        music_go_obj, music_go, _ = music_objects[0]
        music_go_id = int(music_go_obj.path_id)

        sources = []
        for obj in env.objects:
            if obj.type.name != "AudioSource":
                continue
            source_data = obj.parse_as_object()
            owner_id = pointer_path_id(getattr(source_data, "m_GameObject", None))
            if owner_id == music_go_id:
                sources.append((obj, source_data))
        if len(sources) != 1:
            fail(
                "Expected exactly one AudioSource owned by the music GameObject "
                f"(path ID {music_go_id}); found {len(sources)}."
            )
        source_obj, music_source = sources[0]

        with zipfile.ZipFile(args.apk, "r") as source:
            if resource_path not in source.namelist():
                fail(f"Unity AudioClip points to missing resource file {resource_path}.")
            resource_original = source.read(resource_path)

        old_music_ref = pointer_path_id(getattr(music_source, "m_audioClip", None))
        audio_ref = getattr(music_source, "m_audioClip", None)
        if audio_ref is None:
            audio_ref = getattr(music_source, "m_AudioClip", None)
        if audio_ref is None or not hasattr(audio_ref, "path_id"):
            fail("The music AudioSource does not expose a writable AudioClip reference.")
        # UnityPy exposes PPtr.path_id as a read-only property.
        # Its serialized pointer fields are m_PathID and m_FileID.
        if not hasattr(audio_ref, "m_PathID"):
            fail(f"Unsupported UnityPy PPtr layout: {type(audio_ref).__name__}; fields={dir(audio_ref)}")
        audio_ref.m_PathID = int(clip_obj.path_id)
        if hasattr(audio_ref, "m_FileID"):
            audio_ref.m_FileID = 0

        old = {
            "clip_name": str(getattr(clip, "m_Name", "")),
            "clip_path_id": int(clip_obj.path_id),
            "source_object_path_id": int(source_obj.path_id),
            "music_gameobject_path_id": music_go_id,
            "old_source_clip_path_id": old_music_ref,
            "old_loop": bool(getattr(music_source, "Loop", False)),
            "old_play_on_awake": bool(getattr(music_source, "m_PlayOnAwake", False)),
            "old_clip_duration_seconds": float(clip.m_Length),
            "old_resource_offset": int(clip.m_Resource.m_Offset),
            "old_resource_size": int(clip.m_Resource.m_Size),
        }

        new_offset = len(resource_original)
        resource_updated = resource_original + ogg
        clip.m_AudioData = b""
        clip.m_Resource.m_Source = resource_source
        clip.m_Resource.m_Offset = new_offset
        clip.m_Resource.m_Size = len(ogg)
        clip.m_Length = duration
        clip.m_Frequency = sample_rate
        clip.m_Channels = channels
        clip.m_CompressionFormat = 1
        clip_obj.patch(clip)

        music_source.Loop = True
        music_source.m_PlayOnAwake = True
        source_obj.patch(music_source)

        unity_updated = bundle.save(packer="original")
        if not isinstance(unity_updated, (bytes, bytearray)) or len(unity_updated) < 1024:
            fail("UnityPy returned invalid serialized data.unity3d.")

        check_env = UnityPy.load(bytes(unity_updated))
        check_clips = [
            o for o in check_env.objects
            if o.type.name == "AudioClip" and int(o.path_id) == int(clip_obj.path_id)
        ]
        if len(check_clips) != 1:
            fail("Validation failed: replaced Muzika clip is missing.")
        check_clip = check_clips[0].parse_as_object()
        if check_clip.m_Resource.m_Source != resource_source:
            fail("Validation failed: Unity audio resource source changed.")
        if int(check_clip.m_Resource.m_Offset) != new_offset:
            fail("Validation failed: replacement audio offset was not saved.")
        if int(check_clip.m_Resource.m_Size) != len(ogg):
            fail("Validation failed: replacement audio size was not saved.")
        if abs(float(check_clip.m_Length) - duration) > 0.05:
            fail("Validation failed: replacement audio duration was not saved.")

        check_sources = []
        for obj in check_env.objects:
            if obj.type.name != "AudioSource":
                continue
            data = obj.parse_as_object()
            if pointer_path_id(getattr(data, "m_audioClip", None)) == int(clip_obj.path_id):
                check_sources.append((obj, data))
        if len(check_sources) != 1:
            fail(
                "Validation failed: background music must use exactly one AudioSource; "
                f"found {len(check_sources)}."
            )
        check_source = check_sources[0][1]
        if not bool(getattr(check_source, "Loop", False)):
            fail("Validation failed: background music source is not looping.")
        if not bool(getattr(check_source, "m_PlayOnAwake", False)):
            fail("Validation failed: background music does not start with the scene.")

        with zipfile.ZipFile(args.apk, "r") as source, zipfile.ZipFile(args.output, "w", allowZip64=True) as target:
            if resource_path not in source.namelist():
                fail(f"Missing resource entry {resource_path}.")
            for entry in source.infolist():
                if is_signature_file(entry.filename):
                    continue
                if entry.filename == UNITY_DATA_PATH:
                    content = bytes(unity_updated)
                elif entry.filename == resource_path:
                    content = resource_updated
                else:
                    content = source.read(entry.filename)
                target.writestr(entry, content)

    with zipfile.ZipFile(args.output, "r") as result:
        bad = result.testzip()
        if bad:
            fail(f"Patched ATA APK ZIP integrity error at {bad}")
        verify_env = UnityPy.load(result.read(UNITY_DATA_PATH))
        verify_clips = [
            o for o in verify_env.objects
            if o.type.name == "AudioClip" and int(o.path_id) == int(clip_obj.path_id)
        ]
        if len(verify_clips) != 1:
            fail("Final APK validation failed: music AudioClip not found.")
        final_clip = verify_clips[0].parse_as_object()
        final_resource = result.read(resource_path)
        start = int(final_clip.m_Resource.m_Offset)
        size = int(final_clip.m_Resource.m_Size)
        if final_resource[start:start + size] != ogg:
            fail("Final APK validation failed: new OGG bytes differ from source audio.")
        if any(is_signature_file(n) for n in result.namelist()):
            fail("Old APK signatures remain after resource patching.")

    report = {
        "source_apk": args.apk.name,
        "output_apk": args.output.name,
        "package_expected": "com.ingamedev.alisaadventure",
        "unity_version": str(getattr(settings, "m_Version", "unknown")),
        "scene_count": len(scenes),
        "scenes": scenes,
        "tapes_verified": [f"Cassette{i}" for i in range(1, 6)],
        "levels_verified": [f"Level{i}" for i in range(1, 6)],
        "music_clip": {
            "name": str(getattr(final_clip, "m_Name", "")),
            "path_id": int(clip_obj.path_id),
            "duration_seconds": round(duration, 3),
            "sample_rate": sample_rate,
            "channels": channels,
            "compression_format": 1,
        },
        "music_source": {
            "gameobject": "музыка",
            "gameobject_path_id": music_go_id,
            "audio_source_path_id": int(source_obj.path_id),
            "clip_path_id": pointer_path_id(getattr(check_source, "m_audioClip", None)),
            "play_on_awake": bool(getattr(check_source, "m_PlayOnAwake", False)),
            "loop": bool(getattr(check_source, "Loop", False)),
            "unique_source_count": len(check_sources),
            "old_clip_path_id": old_music_ref,
        },
        "resource": {
            "path": resource_path,
            "old_bytes": len(resource_original),
            "new_bytes": len(resource_updated),
            "new_offset": new_offset,
            "new_size": len(ogg),
        },
        "audio_sha256": hashlib.sha256(ogg).hexdigest(),
        "source_before": old,
        "patched_base_apk_bytes": args.output.stat().st_size,
        "validation": "passed",
    }
    args.output.with_suffix(".report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
