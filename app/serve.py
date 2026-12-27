"""Startar appen på http (8000) och https (8443). Kamerans liveläge kräver https i mobilen."""
import datetime as dt, ipaddress, logging, os, signal, subprocess, sys, threading, time
from pathlib import Path
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from . import autobackup, migrate, notify, smart, thumbs, trash

def certificate(data: Path, host: str) -> tuple[Path, Path]:
    """Självsignerat certifikat. Återanvänds, så att mobilerna inte behöver godkänna det igen."""
    crt, key = data / "tls.crt", data / "tls.key"
    now = dt.datetime.now(dt.timezone.utc)
    names = [x509.DNSName("localhost"), x509.DNSName("stowhaus.local")]
    if host:
        try:
            names.append(x509.IPAddress(ipaddress.ip_address(host)))
        except ValueError:
            names.append(x509.DNSName(host))
    if crt.exists() and key.exists():
        old = x509.load_pem_x509_certificate(crt.read_bytes())
        have = old.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        if old.not_valid_after_utc - now > dt.timedelta(days=30) and all(n in have for n in names):
            return crt, key
    private = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Stowhaus")])
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
            .public_key(private.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=820))
            .add_extension(x509.SubjectAlternativeName(names), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(private, hashes.SHA256()))
    key.touch(mode=0o600, exist_ok=True)
    key.write_bytes(private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return crt, key

def backup_loop(data: Path):
    synced = 0.0
    while True:
        try:
            trash.purge(data / "ladkoll.db", data)
        except Exception:
            logging.exception("Kunde inte rensa papperskorgen")
        autobackup.tick(data)
        try:
            thumbs.backfill(data)  # bilder från tidigare versioner får miniatyrer
        except Exception:
            logging.exception("Kunde inte skapa miniatyrer")
        if time.time() - synced >= 3600:  # batterinivåer och döda enheter, en gång i timmen
            synced = time.time()
            try:
                smart.sync(data)
            except Exception as e:
                logging.warning("Kunde inte hämta från Home Assistant: %s", e)
        try:
            notify.tick(data)
        except Exception:
            logging.exception("Notiserna misslyckades")
        time.sleep(600)

def main():
    data = Path(os.getenv("DATA_DIR", "data"))
    data.mkdir(parents=True, exist_ok=True)
    migrate.run(data)  # innan någon server eller bakgrundsjobb rör databasen
    crt, key = certificate(data, urlsplit(os.getenv("BASE_URL", "")).hostname or "")
    base = [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port"]
    procs = [subprocess.Popen(base + [os.getenv("LISTEN_HTTP", "8000")])]
    time.sleep(2)  # den första hinner skapa sina filer innan den andra startar
    procs.append(subprocess.Popen(base + [os.getenv("LISTEN_HTTPS", "8443"), "--ssl-certfile", str(crt), "--ssl-keyfile", str(key)]))

    stopping = []
    def stop(*_):
        stopping.append(True)
        for p in procs:
            p.terminate()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    threading.Thread(target=backup_loop, args=(data,), daemon=True).start()  # bara här, inte i båda servrarna
    while all(p.poll() is None for p in procs):
        time.sleep(1)
    asked = bool(stopping)
    stop()  # dör den ena startar Docker om hela containern
    for p in procs:
        p.wait()
    sys.exit(0 if asked else 1)

if __name__ == "__main__":
    main()
