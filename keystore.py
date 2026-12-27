"""Keep the identity key encrypted and its password in the system key store.

private.pem stays an ordinary PKCS#8 file. A random password encrypts it, and
only the operating system keeps that password. A copied profile folder is then
useless without the user's account. See THREAT_MODEL.md for the limits.

The header of private.pem alone decides whether a password is needed. An
encrypted key never falls back to anything else: without its password the
profile does not open.
"""

import contextlib
import ctypes as C
import json
import os
import re
import secrets
import sys
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

KEY, CERTIFICATE, RECORD = "private.pem", "public.pem", "key-store.json"
ENCRYPTED = b"-----BEGIN ENCRYPTED PRIVATE KEY-----"
LABEL = "Peerweft identity key"
# Passwords of the profiles opened by this process, by record ID.
_open = {}


class Unavailable(OSError):
    """This system offers no usable key store. Nothing has been written."""


class Locked(ValueError):
    """The key is encrypted and its password cannot be read."""

    def __init__(self, reason):
        super().__init__(f"Nie można odblokować klucza prywatnego ({reason})")


# System stores. put() returns text to keep next to the key, get() takes it back.

class Blob(C.Structure):
    _fields_ = [("size", C.c_uint32), ("data", C.c_void_p)]


class Dpapi:
    """Windows encrypts the password for the signed-in user."""

    def __init__(self):
        try:
            self.crypt = C.WinDLL("crypt32", use_last_error=True)
            self.kernel = C.WinDLL("kernel32", use_last_error=True)
        except (AttributeError, OSError) as exc:
            raise Unavailable("brak DPAPI") from exc
        self.kernel.LocalFree.argtypes = [C.c_void_p]
        self.kernel.LocalFree.restype = C.c_void_p
        blob, text = C.POINTER(Blob), C.c_void_p
        for call in (self.crypt.CryptProtectData, self.crypt.CryptUnprotectData):
            call.argtypes = [blob, text, blob, C.c_void_p, C.c_void_p, C.c_uint32, blob]
            call.restype = C.c_int

    def _run(self, call, data, ident):
        def blob(value):
            buffer = C.create_string_buffer(value, len(value))
            return Blob(len(value), C.cast(buffer, C.c_void_p)), buffer

        (source, _a), (entropy, _b) = blob(data), blob(b"peerweft:" + ident.encode())
        out = Blob()
        # 1 = CRYPTPROTECT_UI_FORBIDDEN. Never bind to the machine (4), which
        # would let every local account decrypt the key.
        if not call(C.byref(source), None, C.byref(entropy), None, None, 1, C.byref(out)):
            raise Unavailable(f"błąd DPAPI {C.get_last_error()}")
        try:
            return C.string_at(out.data, out.size)
        finally:
            self.kernel.LocalFree(out.data)

    def put(self, ident, secret):
        return self._run(self.crypt.CryptProtectData, secret, ident).hex()

    def get(self, ident, blob):
        return self._run(self.crypt.CryptUnprotectData, bytes.fromhex(blob), ident)

    def delete(self, ident):
        """The encrypted password lives only in the record."""


class Keychain:
    """The login keychain on macOS. It does not take part in iCloud sync."""

    MISSING = -25300

    def __init__(self):
        root = "/System/Library/Frameworks/"
        try:
            self.lib = C.CDLL(root + "Security.framework/Security")
            self.core = C.CDLL(root + "CoreFoundation.framework/CoreFoundation")
        except OSError as exc:
            raise Unavailable("brak pęku kluczy") from exc
        text, size, ptr = C.c_char_p, C.c_uint32, C.c_void_p
        self.lib.SecKeychainAddGenericPassword.argtypes = [
            ptr, size, text, size, text, size, text, ptr]
        self.lib.SecKeychainFindGenericPassword.argtypes = [
            ptr, size, text, size, text, C.POINTER(size), C.POINTER(ptr), C.POINTER(ptr)]
        self.lib.SecKeychainItemFreeContent.argtypes = [ptr, ptr]
        self.lib.SecKeychainItemDelete.argtypes = [ptr]
        self.core.CFRelease.argtypes = [ptr]
        self.core.CFRelease.restype = None

    @staticmethod
    def _name(ident):
        service, account = LABEL.encode(), ident.encode()
        return None, len(service), service, len(account), account

    def put(self, ident, secret):
        status = self.lib.SecKeychainAddGenericPassword(
            *self._name(ident), len(secret), secret, None)
        if status:
            raise Unavailable(f"błąd pęku kluczy {status}")
        return ""

    def get(self, ident, _):
        size, data = C.c_uint32(), C.c_void_p()
        status = self.lib.SecKeychainFindGenericPassword(
            *self._name(ident), C.byref(size), C.byref(data), None)
        if status:
            raise Unavailable("brak wpisu w pęku kluczy" if status == self.MISSING
                              else f"błąd pęku kluczy {status}")
        try:
            return C.string_at(data.value, size.value)
        finally:
            self.lib.SecKeychainItemFreeContent(None, data)

    def delete(self, ident):
        item = C.c_void_p()
        if not self.lib.SecKeychainFindGenericPassword(
                *self._name(ident), None, None, C.byref(item)):
            try:
                self.lib.SecKeychainItemDelete(item)
            finally:
                self.core.CFRelease(item)


class Attribute(C.Structure):
    _fields_ = [("name", C.c_char_p), ("type", C.c_int)]


class Schema(C.Structure):
    _fields_ = [("name", C.c_char_p), ("flags", C.c_int), ("attributes", Attribute * 32),
                ("reserved", C.c_int), ("pointers", C.c_void_p * 7)]


class Failure(C.Structure):
    _fields_ = [("domain", C.c_uint32), ("code", C.c_int), ("message", C.c_char_p)]


class SecretService:
    """GNOME Keyring, KWallet or KeePassXC through libsecret."""

    def __init__(self):
        try:
            self.lib = C.CDLL("libsecret-1.so.0")
            self.glib = C.CDLL("libglib-2.0.so.0")
        except OSError as exc:
            raise Unavailable("brak biblioteki libsecret") from exc
        ptr, text, error = C.c_void_p, C.c_char_p, C.POINTER(C.POINTER(Failure))
        schema = C.POINTER(Schema)
        self.glib.g_hash_table_new.argtypes = [ptr, ptr]
        self.glib.g_hash_table_new.restype = ptr
        self.glib.g_hash_table_insert.argtypes = [ptr, ptr, ptr]
        self.glib.g_hash_table_unref.argtypes = [ptr]
        self.glib.g_error_free.argtypes = [C.POINTER(Failure)]
        self.lib.secret_password_storev_sync.argtypes = [schema, ptr, text, text, text, ptr, error]
        self.lib.secret_password_lookupv_sync.argtypes = [schema, ptr, ptr, error]
        self.lib.secret_password_lookupv_sync.restype = ptr
        self.lib.secret_password_clearv_sync.argtypes = [schema, ptr, ptr, error]
        self.lib.secret_password_free.argtypes = [ptr]
        self.schema = Schema(b"io.github.peerweft.IdentityKey", 0)
        self.schema.attributes[0] = Attribute(b"profile", 0)

    def _call(self, function, ident, *args):
        name, value = C.create_string_buffer(b"profile"), C.create_string_buffer(ident.encode())
        table = self.glib.g_hash_table_new(C.cast(self.glib.g_str_hash, C.c_void_p),
                                           C.cast(self.glib.g_str_equal, C.c_void_p))
        error = C.POINTER(Failure)()
        try:
            self.glib.g_hash_table_insert(table, C.addressof(name), C.addressof(value))
            result = function(C.byref(self.schema), table, *args, None, C.byref(error))
        finally:
            self.glib.g_hash_table_unref(table)
        if error:
            message = (error.contents.message or b"").decode(errors="replace")
            self.glib.g_error_free(error)
            raise Unavailable("pęk kluczy: " + message[:200])
        return result

    def put(self, ident, secret):
        if not self._call(self.lib.secret_password_storev_sync, ident,
                          b"default", LABEL.encode(), secret):
            raise Unavailable("pęk kluczy odrzucił zapis")
        return ""

    def get(self, ident, _):
        found = self._call(self.lib.secret_password_lookupv_sync, ident)
        if not found:
            raise Unavailable("brak wpisu w pęku kluczy")
        try:
            return C.string_at(found)
        finally:
            self.lib.secret_password_free(found)

    def delete(self, ident):
        self._call(self.lib.secret_password_clearv_sync, ident)


STORES = {"dpapi": Dpapi, "keychain": Keychain, "secret-service": SecretService}
SYSTEM = {"win32": "dpapi", "darwin": "keychain"}


def system():
    """The name of the store of this system. Raise Unavailable without one."""
    name = SYSTEM.get(sys.platform, "secret-service")
    STORES[name]()
    return name


# The profile folder.

def replace(path, data):
    """Replace a private file in one step. A crash leaves the old or the new one."""
    # Files with this ending are never committed.
    temp = path.with_name(f".key-{secrets.token_hex(8)}.pem")
    try:
        with open(temp, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        with contextlib.suppress(OSError):
            temp.unlink(missing_ok=True)
    if os.name != "nt":
        folder = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)


def _record(folder):
    path = folder / RECORD
    if path.is_symlink() or path.stat().st_size > 16384:
        raise ValueError
    value = json.loads(path.read_text(encoding="ascii"))
    if (type(value) is not dict or value.keys() != {"version", "store", "id", "blob"}
            or type(value["version"]) is not int or value["version"] != 1
            or type(value["store"]) is not str or value["store"] not in STORES
            or type(value["id"]) is not str or not re.fullmatch("[0-9a-f]{32}", value["id"])
            or type(value["blob"]) is not str or not re.fullmatch("[0-9a-f]*", value["blob"])):
        raise ValueError
    return value


def _remove(store, ident):
    with contextlib.suppress(OSError):
        STORES[store]().delete(ident)


def _seal(folder, key, store):
    """Return the encrypted key once its password is safe in the store."""
    try:
        previous = _record(folder)
    except (OSError, ValueError):
        previous = None
    ident, secret = secrets.token_hex(16), secrets.token_hex(32).encode()
    backend = STORES[store]()
    blob = backend.put(ident, secret)
    try:
        # Trust only what a later start will be able to read.
        if backend.get(ident, blob) != secret:
            raise Unavailable("pęk kluczy zwrócił inne hasło")
        data = key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8,
                                 ser.BestAvailableEncryption(secret))
        ser.load_pem_private_key(data, secret)
        record = dict(version=1, store=store, id=ident, blob=blob)
        replace(folder / RECORD, json.dumps(record).encode("ascii"))
    except BaseException:
        _remove(store, ident)
        raise
    if previous:
        # Left by an interrupted attempt. No key was ever encrypted with it.
        _remove(previous["store"], previous["id"])
    _open[ident] = secret
    return data


def _data(folder):
    path = Path(folder) / KEY
    if path.is_symlink():
        raise ValueError("Invalid private key file")
    return path.read_bytes()


def create(folder, key, store=None):
    """Write a new key. With a store it never touches the disk unencrypted."""
    path = folder / KEY
    if os.path.lexists(path):
        raise FileExistsError(path)
    data = _seal(folder, key, store) if store else key.private_bytes(
        ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption())
    with open(path, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def protect(folder, store):
    """Encrypt the key of an existing profile. Safe to interrupt and to repeat."""
    data = _data(folder)
    if data.startswith(ENCRYPTED):
        return False
    key = ser.load_pem_private_key(data, None)
    certificate = x509.load_pem_x509_certificate((folder / CERTIFICATE).read_bytes())
    if certificate.public_key() != key.public_key():
        raise ValueError("Klucz prywatny nie pasuje do certyfikatu")
    replace(folder / KEY, _seal(folder, key, store))
    return True


def restrict(folder):
    """Without a system store the file permissions are the only protection."""
    if os.name != "nt" and not (folder / KEY).is_symlink():
        (folder / KEY).chmod(0o600)


def password(folder):
    """None for an unencrypted key."""
    if not _data(folder).startswith(ENCRYPTED):
        return None
    try:
        record = _record(Path(folder))
    except (OSError, ValueError):
        raise Locked("uszkodzony lub brakujący plik " + RECORD) from None
    secret = _open.get(record["id"])
    if secret is None:
        try:
            secret = STORES[record["store"]]().get(record["id"], record["blob"])
        except (OSError, ValueError) as exc:
            raise Locked(exc) from None
        try:
            ser.load_pem_private_key(_data(folder), secret)
        except ValueError:
            raise Locked("hasło z systemu nie pasuje") from None
        _open[record["id"]] = secret
    return secret


def load(folder):
    return ser.load_pem_private_key(_data(folder), password(folder))


def protection(folder):
    """The store that guards the key, or None for file permissions only."""
    return _record(Path(folder))["store"] if password(folder) else None


class Box:
    """AES-256-GCM for text next to the key. Its key comes from the password."""

    VERSION = b"\x01"

    def __init__(self, secret, purpose):
        self.cipher = AESGCM(HKDF(SHA256(), 32, None, purpose).derive(secret))

    def seal(self, data, context):
        nonce = os.urandom(12)
        return self.VERSION + nonce + self.cipher.encrypt(nonce, data, context)

    def open(self, data, context):
        if data[:1] != self.VERSION or len(data) < 29:
            raise ValueError("Unknown format")
        try:
            return self.cipher.decrypt(data[1:13], data[13:], context)
        except InvalidTag:
            raise ValueError("Damaged entry") from None


def box(folder):
    """None when the key itself is not encrypted. Hiding text next to it is no use."""
    secret = password(folder)
    return Box(secret, b"peerweft history v1") if secret else None
