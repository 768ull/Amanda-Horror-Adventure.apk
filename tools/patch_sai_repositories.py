#!/usr/bin/env python3
"""Add reachable legacy Maven mirrors needed by the archived SAI 4.5 project."""
from pathlib import Path
import sys

if len(sys.argv) != 2:
    raise SystemExit("Usage: patch_sai_repositories.py <SAI-root-build.gradle>")

path = Path(sys.argv[1])
source = path.read_text(encoding="utf-8")
needle = """allprojects {
    repositories {
        google()
        jcenter()
"""
replacement = """allprojects {
    repositories {
        google()
        mavenCentral()
        // Archived SAI dependencies that used to be served only from JCenter/Bintray.
        maven { url "https://maven.aliyun.com/repository/jcenter" }
        // Shizuku 11.0.1 was published to the SciJava public Maven repository.
        maven { url "https://maven.scijava.org/content/repositories/public" }
        // Flexbox 2.0.1 mirror.
        maven { url "https://verve.jfrog.io/artifactory/verve-gradle-release" }
        jcenter()
"""
if needle not in source:
    if "maven.aliyun.com/repository/jcenter" in source:
        raise SystemExit("Repository patch already applied")
    raise SystemExit("Patch stopped: allprojects.repositories anchor not found")
source = source.replace(needle, replacement, 1)
path.write_text(source, encoding="utf-8")
print("Added Maven Central, JCenter mirror, SciJava and Verve repositories")
