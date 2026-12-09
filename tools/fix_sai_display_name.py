#!/usr/bin/env python3
"""Patch Aefyr/SAI so missing ContentResolver DISPLAY_NAME metadata is non-fatal."""
from pathlib import Path
import sys

if len(sys.argv) != 2:
    raise SystemExit("Usage: fix_sai_display_name.py <ContentUriFileDescriptor.java>")

path = Path(sys.argv[1])
source = path.read_text(encoding="utf-8")

required_imports = [
    "import android.database.Cursor;",
    "import android.provider.OpenableColumns;",
    "import java.util.Locale;",
]
anchor = "import android.content.Context;"
if anchor not in source:
    raise SystemExit("Patch stopped: expected import anchor was not found")
for imp in required_imports:
    if imp not in source:
        source = source.replace(anchor, anchor + "\n" + imp, 1)
        anchor = imp

old_method = '''    @Override
    public String name() throws Exception {
        String name = mDocumentFile.getName();
        if (name == null)
            throw new BadContentProviderException("DISPLAY_NAME column is null");

        return name;
    }
'''

new_method = '''    @Override
    public String name() throws Exception {
        // Some DownloadProvider implementations do not expose the DocumentsContract
        // DISPLAY_NAME column. Do not abort installation just because that metadata is absent.
        String name = null;
        if (mDocumentFile != null) {
            try {
                name = mDocumentFile.getName();
            } catch (Exception ignored) {
                // Try the OpenableColumns metadata and URI path below.
            }
        }

        if (!isEmpty(name))
            return name;

        try (Cursor cursor = mContentResolver.query(
                mContentUri,
                new String[]{OpenableColumns.DISPLAY_NAME},
                null,
                null,
                null)) {
            if (cursor != null && cursor.moveToFirst()) {
                int column = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                if (column >= 0 && !cursor.isNull(column)) {
                    name = cursor.getString(column);
                    if (!isEmpty(name))
                        return name;
                }
            }
        } catch (Exception ignored) {
            // Providers are allowed to omit optional metadata.
        }

        String lastPathSegment = mContentUri != null ? mContentUri.getLastPathSegment() : null;
        if (!isEmpty(lastPathSegment)) {
            lastPathSegment = Uri.decode(lastPathSegment);
            if (lastPathSegment.toLowerCase(Locale.US).endsWith(".apk"))
                return lastPathSegment;
        }

        // The SAI VIEW intent reaches this code for an APK URI. A stable .apk fallback
        // lets the APK source filter continue even when the provider hides its filename.
        int uriHash = mContentUri != null ? mContentUri.toString().hashCode() : 0;
        return "download-" + Integer.toHexString(uriHash) + ".apk";
    }

    private static boolean isEmpty(String value) {
        return value == null || value.trim().length() == 0;
    }
'''

if old_method not in source:
    if "public String name() throws Exception" in source and "download-" in source:
        raise SystemExit("Patch already applied")
    raise SystemExit("Patch stopped: expected original name() method was not found")

source = source.replace(old_method, new_method, 1)
path.write_text(source, encoding="utf-8")
print("Patched ContentUriFileDescriptor.name(): DISPLAY_NAME fallback enabled")
