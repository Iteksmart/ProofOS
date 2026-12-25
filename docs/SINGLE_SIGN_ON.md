# Single sign-on (SAML 2.0)

People sign in to ProofOS with their work account. Each workspace connects its own identity provider: Microsoft Entra ID,
Okta, Google Workspace or another SAML 2.0 provider. It is part of the Professional and Assured plans and is for business
workspaces.

Tested with signed replies from a test provider, in the API tests and in a browser. Not yet tested against a live Entra ID
or Okta tenant, so use **Test sign-in** before you turn it on.

## Set it up

You need to be an administrator in ProofOS and at your provider. In ProofOS open **Admin**, find **Single sign-on** and
choose **Set up single sign-on**. ProofOS shows three addresses that belong to your workspace only.

### Microsoft Entra ID

1. **Enterprise applications → New application → Create your own application**, and pick the option for an application
   that is not in the gallery.
2. **Single sign-on → SAML → Basic SAML Configuration**: copy in the **Identifier**, **Reply URL** and **Sign on URL**
   from ProofOS.
3. Under **Attributes & Claims**, the **Unique User Identifier (Name ID)** must be the address the person has in ProofOS.
   The default, `user.userprincipalname`, is right when that is their email address. Otherwise choose `user.mail`.
4. Copy the **App Federation Metadata Url** into ProofOS as the metadata address and choose **Save provider**.
5. **Users and groups**: assign the people who may sign in, including yourself.

### Okta

1. **Applications → Create App Integration → SAML 2.0**.
2. **Single sign-on URL**: the first address in ProofOS. **Audience URI (SP Entity ID)**: the second.
3. **Name ID format**: EmailAddress. **Application username**: Email.
4. On the **Sign On** tab copy the **Metadata URL** into ProofOS and choose **Save provider**.
5. **Assignments**: assign the people who may sign in, including yourself.

Any other provider: send the email address as the Name ID, or in an attribute called `email`, and sign the assertion or
the whole response with SHA-256. If there is no metadata address, paste the metadata XML.

## Test it, then turn it on

1. **Test sign-in** sends you to your provider and back. You stay signed in to ProofOS, and nobody else is affected.
2. Tick **People can sign in this way**. On the sign-in page they enter their email and choose **Continue with single
   sign-on**, or open the sign-on address directly.
3. If you want, tick **Everyone must sign in this way**. Everyone except administrators is signed out, and passwords and
   Google stop working for them.

Administrators can always use their password or Google as well, so a problem at the provider cannot lock everyone out.
Protect those accounts with an authenticator app.

## What it does and does not do

- **It does not add people.** Someone needs an account in the workspace first: add them under **Admin**, or let your
  provider do it (see `PROVISIONING.md`).
- **It only opens your workspace.** A provider can never sign in someone who belongs to another workspace.
- **Someone who is turned off in ProofOS stays out**, whatever the provider says. Someone who is only removed at the
  provider keeps an open ProofOS session until it runs out; provisioning ends it at once.
- **Certificates:** with a metadata address, ProofOS picks up a new certificate by itself. With pasted XML you paste the
  new metadata; the card warns you 30 days before the old one runs out.
- **Changing to a different provider** turns single sign-on off until you have tested the new one.
- **If the plan ends**, single sign-on stops and passwords and Google work again for everyone.
- Not supported: encrypted assertions, single logout, OpenID Connect.

## If a sign-in is refused

The person sees a short message. The administrator sees the exact reason in the **Single sign-on** card.

| Reason | What to do |
|---|---|
| is not a valid audience | The Identifier / Audience URI at the provider is not the one in the card |
| Signature validation failed | The provider uses a certificate ProofOS does not know: save the metadata again |
| Deprecated signature algorithm | Set the provider to sign with SHA-256 |
| has no email address | Send the email address as the Name ID |
| Could not validate timestamp | The clock of the provider or the ProofOS server is wrong |
| "is not in this workspace" (shown to the person) | The address at the provider differs from the one in ProofOS |

## For whoever runs the server

`WEB_URL` must be the public address of ProofOS; the three addresses are built from it. Nothing else needs setting. The
earlier `SAML_IDP_METADATA_URL`, `SAML_ENTITY_ID` and `SAML_ACS_URL` settings, one provider for the whole server, are no
longer read: set the provider up in the workspace instead.
