# Desktop SMB3 validation and release gates

The current desktop storage routes use only an injected scoped connector. The new
credential provider binds a future vault lease to an owner ID, an approved
destination ID, and a digest of its exact canonical UNC target. It has no default
vault, Windows credential access, password persistence, or background reads.
Changing a target requires provisioning a new matching record through a trusted
owner-local workflow, not preserving the previous secret by ID alone.

The [smbprotocol 1.17.0 release](https://pypi.org/project/smbprotocol/1.17.0/) is pinned for the Windows desktop and CI. A wrapper around its standard blocking
high-level operations does not yet satisfy the connector contract:

- The tagged [session connect code](https://github.com/jborean93/smbprotocol/blob/v1.17.0/src/smbprotocol/session.py#L254-L292)
  builds the authentication context with a hostname but does not independently
  establish owner-pinned server identity before the authentication exchange. Its
  session setup response wait does not pass an explicit timeout. Do not infer
  server identity from a matching DNS string or the eventual encryption flag.
- The tagged [file write and flush code](https://github.com/jborean93/smbprotocol/blob/v1.17.0/src/smbprotocol/open.py#L1279-L1382)
  does not pass an explicit timeout when receiving standard responses. The low-level
  [receive implementation](https://github.com/jborean93/smbprotocol/blob/v1.17.0/src/smbprotocol/connection.py#L957-L984)
  accepts a timeout with a minimum wait granularity, so prove the entire deadline
  and teardown, not just one receive call. Returning an HTTP timeout is not enough
  if a worker can continue to send credentials, write, or survive disconnect.

## Temporary share validation

Each native connection profile accepts an owner-authorized temporary UNC subdirectory,
a dedicated TLS port and the SHA-256 digest of the exact server leaf certificate.
The TLS listener must be on the designated non-production file server and bound
to its SMB service. Obtain the digest independently from its administrator.
Do not trust a certificate learned from the same unauthenticated connection.
A standard TCP share alone cannot satisfy this mode.

The native form starts with account and password disabled. The worker checks the
pin and negotiates SMB 3.1.1 on the same TLS stream. A change of address, expiry
or loss of that channel invalidates the form. Only explicit native submission
authorizes the one-file operation. Credentials stay in the native app and its
one-use worker. No credential is accepted through the web API or environment.

The check creates an exclusive delete-on-close file, flushes 16 bytes, reads
up to 17 and compares SHA-256. After closing it, a separate non-creating open
must report that the name disappeared. On transport loss the outcome remains
unconfirmed until independently checked. Never remove a replacement by name.

Loopback and fixture tests do not establish real share access. Release still
requires an authorized server run, failure cleanup and independent download,
disconnect and resume validation. The native editor saves a profile as unverified until the complete check passes.
The profile index and credentials are separate Windows current-user DPAPI
records. The settings page receives only a display name, last result and time.
Reusing credentials requires a new successful identity check and explicit
selection in the native form. Saving a profile does not authorize downloads.
