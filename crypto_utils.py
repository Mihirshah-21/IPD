import binascii
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.hazmat.primitives import serialization
from cryptography.exceptions import InvalidSignature

# ==========================================
# DOCTOR KEY PAIR (Phase 0 — Hardcoded)
# Phase 2: Replace with per-hospital generated key pairs
# ==========================================
DOCTOR_PUB_HEX  = "0daaed503ec6ccafc4bd020db73ae1fe5e6de287dc6252e3634be22855f9fa8b"
DOCTOR_PRIV_HEX = "c0cf3350e3f27b4f020aaa04efe18952b3d6b7943d36cbe4612f9ccb5404069a"


def verify_doctor_signature(message: str, signature_hex: str, public_key_hex: str = DOCTOR_PUB_HEX) -> bool:
    """
    Verifies that a message was signed by the valid doctor's private key.
    Used by reception_node.py on every /api/status_update call.
    """
    try:
        pub_bytes  = binascii.unhexlify(public_key_hex)
        public_key = ed25519.Ed25519PublicKey.from_public_bytes(pub_bytes)
        sig_bytes  = binascii.unhexlify(signature_hex)
        public_key.verify(sig_bytes, message.encode('utf-8'))
        return True
    except (InvalidSignature, binascii.Error, ValueError) as e:
        print(f"[Crypto] Signature verification failed: {e}")
        return False


def sign_message(message: str, private_key_hex: str = DOCTOR_PRIV_HEX) -> str:
    """
    Server-side signing — used by Phase 1C delegation system.
    When a nurse submits a status update with a valid PIN, the server
    signs on behalf of the doctor using the stored private key.
    Returns the hex-encoded Ed25519 signature.
    """
    try:
        priv_bytes  = binascii.unhexlify(private_key_hex)
        private_key = ed25519.Ed25519PrivateKey.from_private_bytes(priv_bytes)
        signature   = private_key.sign(message.encode('utf-8'))
        return signature.hex()
    except Exception as e:
        print(f"[Crypto] Server-side signing failed: {e}")
        raise

def generate_keypair():
    """Generates a new Ed25519 keypair and returns (private_key_hex, public_key_hex)"""
    private_key = ed25519.Ed25519PrivateKey.generate()
    public_key = private_key.public_key()
    
    priv_bytes = private_key.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption()
    )
    pub_bytes = public_key.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw
    )
    
    return priv_bytes.hex(), pub_bytes.hex()
