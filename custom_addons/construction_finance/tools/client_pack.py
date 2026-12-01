"""Пакет данных ЖК (пакет клиента).

Всё, что у застройщика своё (ЖК, блоки, квартиры, планы, контуры,
шаблоны договоров, реквизиты), готовится в «мастерской» и переносится
к клиенту одним подписанным файлом. Программа (ядро) обновляется отдельно.

Файл StroyERP-pack-<код>.zip:
    pack-info.json  {"format", "client", "version", "sha256", "sig", "notes", "date", "project"}
    payload.zip     pack.json + images/<sha1>.<ext>
Подпись sig = Ed25519("pack|<client>|<version>|<sha256>") ключом Actually_team.

Через интернет: GitHub Release с тегом pack-<код> и файлами
    pack-<код>.json           (= pack-info.json + "url")
    StroyERP-pack-<код>.zip
"""
import base64
import datetime
import hashlib
import io
import json
import os
import re
import zipfile

from odoo.addons.construction_core.tools.license_pubkey import PUBLIC_KEY
from odoo.addons.construction_core.tools.update_config import UPDATE_REPO

FORMAT = 1
CODE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")
DEFAULT_KEY = os.path.join(os.path.expanduser("~"), "StroyERP-keys", "private_key.txt")


def b64e(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def b64d(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign_message(client, version, sha):
    return ("pack|%s|%s|%s" % (client, version, sha)).encode()


def channel_urls(client):
    base = "https://github.com/%s/releases/download/pack-%s/" % (UPDATE_REPO, client)
    return base + "pack-%s.json" % client, base + "StroyERP-pack-%s.zip" % client


def find_private_key(path=None):
    candidates = [path] if path else []
    candidates.append(DEFAULT_KEY)
    # Служба Windows работает не от пользователя — поищем в профилях
    users = os.path.join(os.environ.get("SystemDrive", "C:") + os.sep, "Users")
    if os.path.isdir(users):
        for name in os.listdir(users):
            candidates.append(os.path.join(users, name, "StroyERP-keys", "private_key.txt"))
    for cand in candidates:
        if cand and os.path.isfile(cand):
            return cand
    return None


def build_package(pack, images, client, version, notes, key_path):
    """pack (dict), images {name: bytes} -> (zip_bytes, info dict)."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    with open(key_path, encoding="utf-8") as f:
        key = Ed25519PrivateKey.from_private_bytes(b64d(f.read().strip()))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("pack.json", json.dumps(pack, ensure_ascii=False, indent=1))
        for name, data in sorted(images.items()):
            z.writestr("images/" + name, data, compress_type=zipfile.ZIP_STORED)
    payload = buf.getvalue()
    sha = hashlib.sha256(payload).hexdigest()
    info = {
        "format": FORMAT,
        "client": client,
        "version": version,
        "sha256": sha,
        "notes": notes or "",
        "date": datetime.date.today().strftime("%d.%m.%Y"),
        "project": pack["project"]["name"],
        "uid": pack["uid"],
        "sig": b64e(key.sign(sign_message(client, version, sha))),
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
        z.writestr("pack-info.json", json.dumps(info, ensure_ascii=False, indent=1))
        z.writestr("payload.zip", payload)
    return out.getvalue(), info


def read_package(data):
    """bytes -> (info, pack, images {name: bytes}) или ValueError."""
    if not PUBLIC_KEY:
        raise ValueError("В программе не задан ключ проверки.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            info = json.loads(z.read("pack-info.json"))
            payload = z.read("payload.zip")
    except Exception:
        raise ValueError("Файл не является пакетом данных ЖК «Строительной ERP».")
    sha = hashlib.sha256(payload).hexdigest()
    if sha != info.get("sha256"):
        raise ValueError("Пакет повреждён (контрольная сумма не совпадает).")
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        Ed25519PublicKey.from_public_bytes(b64d(PUBLIC_KEY)).verify(
            b64d(info["sig"]), sign_message(info["client"], info["version"], sha))
    except Exception:
        raise ValueError("Подпись пакета не совпадает — пакет подготовлен не Actually_team.")
    if info.get("format", 1) > FORMAT:
        raise ValueError("Пакет сделан для более новой версии программы — сначала обновите программу.")
    images = {}
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        pack = json.loads(z.read("pack.json"))
        for name in z.namelist():
            if name.startswith("images/") and not name.endswith("/"):
                images[name[len("images/"):]] = z.read(name)
    return info, pack, images


def fetch_info(client, timeout=20):
    import requests
    url, _zip = channel_urls(client)
    r = requests.get(url, timeout=timeout)
    if r.status_code == 404:
        raise LookupError("Пакет для «%s» ещё не опубликован." % client)
    r.raise_for_status()
    return r.json()


def download(url, timeout=120):
    import requests
    with requests.get(url, timeout=timeout) as r:
        r.raise_for_status()
        return r.content
