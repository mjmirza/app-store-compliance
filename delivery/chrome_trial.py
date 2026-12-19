"""Offline, first-upload checks for unpacked MV3 projects under extension/."""
import hashlib
import json
import re
import zipfile
from pathlib import Path


def verify_archive(source, archive):
    files = {}
    for path in source.rglob("*"):
        if path.is_symlink():
            raise ValueError("extension/ 内のリンクは対象外です。")
        if path.is_file() and path.name not in {".DS_Store", "Thumbs.db"}:
            files[path.relative_to(source).as_posix()] = path
    if "manifest.json" not in files:
        raise ValueError("extension/manifest.json が必要です。")
    try:
        with zipfile.ZipFile(archive) as package:
            names = package.namelist()
            if len(names) != len(files) or set(names) != files.keys():
                raise ValueError("ZIP の内容が extension/ のファイル一覧と一致しません。")
            for item in package.infolist():
                path = files[item.filename]
                if (item.file_size != path.stat().st_size or item.flag_bits & 1
                        or (item.external_attr >> 28) == 10 or package.read(item) != path.read_bytes()):
                    raise ValueError("ZIP が古いか、リンクまたは暗号化された項目があります。")
    except (zipfile.BadZipFile, NotImplementedError) as exc:
        raise ValueError("ZIP を読み取れません。") from exc
    return files


def inspect(repo: Path, archive: Path):
    source = repo / "extension"
    if source.is_symlink() or archive.is_symlink():
        raise ValueError("実体のフォルダと ZIP を指定してください。")
    files = verify_archive(source, archive)
    manifest = json.loads(files["manifest.json"].read_text(encoding="utf-8"))
    version = manifest.get("version", "")
    if (manifest.get("manifest_version") != 3 or not isinstance(version, str)
            or not re.fullmatch(r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){0,3}", version)
            or not 0 < max(map(int, version.split("."))) <= 65535):
        raise ValueError("Manifest V3 と有効な version が必要です。")
    refs = [manifest.get("icons", {}).get("128")]
    if "background" in manifest:
        refs.append(manifest["background"].get("service_worker"))
    if not all(ref in files for ref in refs):
        raise ValueError("128px アイコンまたはサービスワーカーを確認してください。")
    return {"state": "archive_checked", "submitted": False, "store_verified": False,
            "version": version, "files": len(files), "archive": str(archive.resolve()),
            "sha256": hashlib.sha256(archive.read_bytes()).hexdigest()}
