#!/bin/sh
# Erzeugt ein selbstsigniertes Zertifikat, mit dem Documenso fertige PDFs versiegelt.
# Für Produktion: Zertifikat einer anerkannten CA verwenden (Vertrauensanzeige in PDF-Readern).
# Aufruf: DOCUMENSO_SIGNING_PASSPHRASE=... ./infra/documenso/generate-cert.sh
set -eu

DIR="$(cd "$(dirname "$0")" && pwd)"
: "${DOCUMENSO_SIGNING_PASSPHRASE:?DOCUMENSO_SIGNING_PASSPHRASE fehlt}"
SUBJECT="${DOCUMENSO_CERT_SUBJECT:-/C=DE/L=Duesseldorf/O=openemployed/CN=openemployed Signatur}"

if [ -d "$DIR/cert.p12" ]; then
  # Docker legt bei fehlender Datei ein leeres Verzeichnis für den Bind-Mount an
  rmdir "$DIR/cert.p12" 2>/dev/null || {
    echo "FEHLER: $DIR/cert.p12 ist ein nicht-leeres Verzeichnis – bitte manuell entfernen." >&2
    exit 1
  }
fi

if [ -f "$DIR/cert.p12" ]; then
  echo "cert.p12 existiert bereits – nichts zu tun."
  exit 0
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

openssl req -x509 -newkey rsa:3072 -sha256 -days 3650 -nodes \
  -keyout "$TMP/key.pem" -out "$TMP/cert.pem" -subj "$SUBJECT" 2>/dev/null

# OpenSSL 3.x nutzt standardmäßig AES-256-CBC/PBKDF2, was ältere PKCS#12-Parser (node-forge in Documenso) ablehnen können
LEGACY_FLAG=""
if openssl pkcs12 -help 2>&1 | grep -q -- "-legacy"; then
  LEGACY_FLAG="-legacy"
fi

# shellcheck disable=SC2086
openssl pkcs12 -export $LEGACY_FLAG -out "$DIR/cert.p12" \
  -inkey "$TMP/key.pem" -in "$TMP/cert.pem" \
  -passout env:DOCUMENSO_SIGNING_PASSPHRASE

chmod 644 "$DIR/cert.p12"
echo "Signaturzertifikat erzeugt: $DIR/cert.p12"
