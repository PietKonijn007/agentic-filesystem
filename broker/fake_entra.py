"""Signs tokens that look like Entra's, for tests only. The layout follows Microsoft's published example."""
import json
import sys
import time

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

TENANT = "aaaabbbb-0000-cccc-1111-dddd2222eeee"
AUDIENCE = "00001111-aaaa-2222-bbbb-3333cccc4444"
FINANCE = "30cf4c22-9985-4ef7-8756-91cc888176bd"  # the blueprint: the type of agent
AGENTS = {"fin-a": "aaaaaaaa-0000-1111-2222-aaaaaaaaaaaa", "fin-b": "aaaaaaaa-0000-1111-2222-bbbbbbbbbbbb"}


def new_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def claims(agent="fin-a", now=None, **changes):
    """Claims of an agent that acts for itself. A change to None removes the claim."""
    now = int(time.time()) if now is None else now
    out = {"aud": AUDIENCE, "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0", "iat": now, "nbf": now, "exp": now + 29100,
           "azp": "11112222-bbbb-3333-cccc-4444dddd5555", "idtyp": "app", "oid": AGENTS[agent], "sub": AGENTS[agent],
           "roles": ["Files.Ticket"], "tid": TENANT, "uti": "m5RaaRnoFUyp2TbSCAAAAA", "ver": "2.0", "xms_act_fct": "3 9 11",
           "xms_sub_fct": "9 3 11", "xms_idrel": "7 10", "xms_par_app_azp": FINANCE, **changes}
    return {k: v for k, v in out.items() if v is not None}


def rows():
    return [{"oid": oid, "blueprint": FINANCE, "account": name, "status": "active"} for name, oid in AGENTS.items()]


def sign(content, key, kid="key-1", algorithm="RS256"):
    return jwt.encode(content, key, algorithm=algorithm, headers={"kid": kid})


if __name__ == "__main__":  # setup <folder> | token <folder> <agent>
    action, folder, *rest = sys.argv[1:]
    if action == "setup":
        key = new_key()
        with open(f"{folder}/entra.pem", "wb") as f:
            f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        public = {**jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True), "kid": "key-1", "use": "sig"}
        with open(f"{folder}/public/keys.json", "w") as f:
            json.dump({"keys": [public]}, f)
        with open(f"{folder}/public/agents.json", "w") as f:
            json.dump(rows(), f)
    else:
        with open(f"{folder}/entra.pem") as f:
            print(sign(claims(rest[0]), f.read()))
