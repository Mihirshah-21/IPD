import binascii
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.hazmat.primitives import serialization
from cryptography.exceptions import InvalidSignature

# Hardcoded Doctor Public Key for phase 0 simulation
DOCTOR_PUB_HEX = "0daaed503ec6ccafc4bd020db73ae1fe5e6de287dc6252e3634be22855f9fa8b"

def verify_doctor_signature(message: str, signature_hex: str) -> bool:
    """Verifies that the message was signed by the valid doctor."""
    try:
        pub_bytes = binascii.unhexlify(DOCTOR_PUB_HEX)
        public_key = ed25519.Ed25519PublicKey.from_public_bytes(pub_bytes)
        sig_bytes = binascii.unhexlify(signature_hex)
        message_bytes = message.encode('utf-8')
        
        public_key.verify(sig_bytes, message_bytes)
        return True
    except (InvalidSignature, binascii.Error, ValueError) as e:
        print(f"Signature Verification Failed: {e}")
        return False
