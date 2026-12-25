# User provisioning (SCIM 2.0)

Your identity provider adds people to ProofOS, sets their role from their groups, and turns them off when they leave.
Part of the Professional and Assured plans. Works for business workspaces.

Tested with the request formats Microsoft Entra ID and Okta document. It has not yet been run against a live tenant of
either; do a first run with one test person.

## 1. In ProofOS

1. **Admin → Provisioning from your identity provider.** Choose the role new people start with (Viewer is safest).
2. **Connect.** Copy the address and the secret token. The token is shown once; only its hash is stored.

## 2a. Microsoft Entra ID

1. **Enterprise applications → New application → Create your own application** (non-gallery).
2. **Provisioning → Automatic.** Tenant URL: the address from ProofOS. Secret token: the token. **Test connection.**
3. Under **Mappings**, `userName` must be the email address the person signs in with. Use `mail` if the user principal name is different.
4. **Users and groups:** assign who should have ProofOS. Then turn provisioning **On**.

## 2b. Okta

1. Open your ProofOS app integration (**General → App Settings → Provisioning: SCIM**).
2. **Provisioning → Integration.** Base URL: the address. Unique identifier field: `userName`. Authentication: **HTTP Header**, with the token.
   Tick push new users, push profile updates and push groups.
3. **To App:** enable create, update and deactivate users. Assign people, and add groups under **Push Groups**.

## 3. Roles

Groups appear in ProofOS after the first sync and give nothing until an administrator chooses a role for each.
Someone in several groups gets the highest role. Leaving all of them returns the person to the starting role.
While a group decides, the role cannot be changed by hand.

## What happens when

| At the identity provider | In ProofOS |
|---|---|
| Person assigned | Account created with the starting role, or an account already in the workspace is linked |
| Email or name changed | Changed here; open tickets follow the new address |
| Person unassigned or disabled | Signed out everywhere at once; temporary access, remote sessions, on-call shifts and notifications end |
| Person deleted | The same. The account stays, turned off, until an administrator removes it; time, approvals and signed records are kept |
| Person comes back | Turned on again with the starting role if they had been deleted |

## Safeguards

- The last active administrator is never turned off or demoted. ProofOS answers with an error and shows it in the card.
  Keep one administrator who is not managed by the identity provider.
- Someone an administrator turned off by hand stays off until an administrator turns them on.
- If the plan no longer includes provisioning, no new people are added, but leavers are still turned off.
- Every change is in the signed record, with the identity provider as the actor.

## Signing in

New people have no password. They use your single sign-on (see `SINGLE_SIGN_ON.md`), Google, or **Forgot password** to set one.

## Reference

Base path `/v1/scim/v2`: `Users`, `Groups`, `ServiceProviderConfig`, `Schemas`, `ResourceTypes`. Filters: `eq`, joined by
`and`. Up to 200 results a page. Not supported: bulk, sorting, ETags, password changes.
