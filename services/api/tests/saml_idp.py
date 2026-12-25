"""A small SAML identity provider that signs its replies, for the API tests and (from the command line) the browser tests.

    python tests/saml_idp.py new                     prints a key, a certificate and the metadata as JSON
    python tests/saml_idp.py reply < request.json    prints a signed reply, base64
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import sys

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from onelogin.saml2.constants import OneLogin_Saml2_Constants as C
from onelogin.saml2.utils import OneLogin_Saml2_Utils

REDIRECT = C.BINDING_HTTP_REDIRECT


def _t(minutes=0):
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


class Idp:
    """An identity provider. Everything about a reply can be changed, to try what an attacker would."""

    def __init__(self, entity_id="https://idp.example.test/one", days=365):
        self.entity_id = entity_id
        self.new_key(days)

    def new_key(self, days=365):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "idp")])
        start = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)
        cert = x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(
            x509.random_serial_number()).not_valid_before(start).not_valid_after(start + dt.timedelta(days=days)).sign(key, hashes.SHA256())
        self.key = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
        self.cert = cert.public_bytes(serialization.Encoding.PEM).decode()

    def metadata(self, sso="https://idp.example.test/sso"):
        body = "".join(self.cert.split("\n")[1:-2])
        return (f'<md:EntityDescriptor xmlns:md="{C.NS_MD}" entityID="{self.entity_id}"><md:IDPSSODescriptor protocolSupportEnumeration="{C.NS_SAMLP}">'
                f'<md:KeyDescriptor use="signing"><ds:KeyInfo xmlns:ds="{C.NS_DS}"><ds:X509Data><ds:X509Certificate>{body}</ds:X509Certificate></ds:X509Data></ds:KeyInfo></md:KeyDescriptor>'
                f'<md:SingleSignOnService Binding="{REDIRECT}" Location="{sso}"/></md:IDPSSODescriptor></md:EntityDescriptor>')

    def reply(self, here, request_id, email, *, signed="assertion", inner_id=None, audience=None, issuer=None, expires=5, attribute="", old_algorithm=False, raw=False):
        inner = request_id if inner_id is None else inner_id
        audience = here["entity_id"] if audience is None else audience
        issuer = issuer or self.entity_id
        attrs = f'<saml:AttributeStatement><saml:Attribute Name="email"><saml:AttributeValue>{attribute}</saml:AttributeValue></saml:Attribute></saml:AttributeStatement>' if attribute else ""
        restriction = f"<saml:AudienceRestriction><saml:Audience>{audience}</saml:Audience></saml:AudienceRestriction>" if audience else ""
        assertion = (f'<saml:Assertion xmlns:saml="{C.NS_SAML}" ID="_a{abs(hash((request_id, email)))}" Version="2.0" IssueInstant="{_t()}"><saml:Issuer>{issuer}</saml:Issuer>'
                     f'<saml:Subject><saml:NameID>{email}</saml:NameID><saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer">'
                     f'<saml:SubjectConfirmationData NotOnOrAfter="{_t(expires)}" Recipient="{here["acs_url"]}"{f" InResponseTo={chr(34)}{inner}{chr(34)}" if inner else ""}/></saml:SubjectConfirmation></saml:Subject>'
                     f'<saml:Conditions NotBefore="{_t(-20)}" NotOnOrAfter="{_t(expires)}">{restriction}</saml:Conditions>'
                     f'<saml:AuthnStatement AuthnInstant="{_t()}"><saml:AuthnContext><saml:AuthnContextClassRef>urn:oasis:names:tc:SAML:2.0:ac:classes:unspecified</saml:AuthnContextClassRef></saml:AuthnContext></saml:AuthnStatement>{attrs}</saml:Assertion>')
        how = (C.RSA_SHA1, C.SHA1) if old_algorithm else (C.RSA_SHA256, C.SHA256)
        if signed == "assertion":
            assertion = OneLogin_Saml2_Utils.add_sign(assertion, self.key, self.cert, sign_algorithm=how[0], digest_algorithm=how[1]).decode()
        xml = (f'<samlp:Response xmlns:samlp="{C.NS_SAMLP}" xmlns:saml="{C.NS_SAML}" ID="_r1" Version="2.0" IssueInstant="{_t()}" Destination="{here["acs_url"]}"'
               f'{f" InResponseTo={chr(34)}{request_id}{chr(34)}" if request_id else ""}><saml:Issuer>{issuer}</saml:Issuer>'
               f'<samlp:Status><samlp:StatusCode Value="{C.STATUS_SUCCESS}"/></samlp:Status>{assertion}</samlp:Response>')
        if signed == "response":
            xml = OneLogin_Saml2_Utils.add_sign(xml, self.key, self.cert, sign_algorithm=how[0], digest_algorithm=how[1]).decode()
        return xml if raw else base64.b64encode(xml.encode()).decode()


if __name__ == "__main__":
    if sys.argv[1] == "new":
        made = Idp()
        print(json.dumps({"key": made.key, "cert": made.cert, "metadata": made.metadata()}))
    else:
        asked = json.load(sys.stdin)
        idp = Idp()
        idp.key, idp.cert = asked["key"], asked["cert"]
        print(idp.reply(asked["here"], asked["request_id"], asked["email"]))
