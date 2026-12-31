# Security Policy

## Supported Versions

| Version | Supported          |
| ------- | ------------------ |
| 3.0.x   | :white_check_mark: |

## Reporting a Vulnerability

If you discover a security vulnerability in eDB, please report it responsibly.

### How to Report

1. **Do NOT open a public GitHub issue** for security vulnerabilities.
2. Report it through the channel in the [EmbeddedOS organisation security policy](https://github.com/embeddedos-org/.github/blob/master/SECURITY.md)
3. Include the following in your report:
   - Description of the vulnerability
   - Steps to reproduce
   - Potential impact
   - Suggested fix (if any)

### What to Expect

- **Acknowledgment** within 48 hours of your report
- **Assessment** within 5 business days
- **Fix timeline** communicated within 10 business days
- **Credit** in the security advisory (unless you prefer anonymity)

## Security Best Practices for eDB Users

### Authentication
- There is no default account: create the first admin with `edb admin create` or `EDB_CREATE_ADMIN`, and choose its password yourself
- Set `EDB_JWT_SECRET` to a random value of at least 256 bits (32 bytes)
- Changing `EDB_JWT_SECRET` signs every user out; do it if the secret may have leaked
- Refresh tokens are single-use, and changing a password ends every session of that user; neither needs to be enabled

### Encryption
- Always enable TLS for production deployments
- eDB does not encrypt the database file or what the stores write. Encrypt sensitive fields in your application with `EncryptionManager` (AES-256-GCM), or use an encrypted disk
- Store encryption keys separately from the database
- Use environment variables or a secrets manager for keys

### Network
- Bind the API server to `127.0.0.1` unless external access is required
- Use a reverse proxy (nginx, Caddy) for TLS termination in production
- Leave rate limiting on (`EDB_RATE_LIMIT_ENABLED`, on by default). It counts requests in each worker process and by connection address, so behind a proxy limit requests there too

### Access Control
- Follow the principle of least privilege for RBAC roles
- Regularly audit user permissions
- Remove unused accounts promptly

### Monitoring
- Enable audit logging in production
- Monitor for unusual query patterns
- Set up alerts for authentication failures

## Security Features in eDB

- **JWT Authentication** with access and refresh tokens
- **Role-Based Access Control (RBAC)** with granular permissions
- **AES-256-GCM field encryption** as a helper (`EncryptionManager`) for the fields your application chooses; nothing is encrypted automatically
- **Parameterized Queries** to prevent SQL injection
- **Input Sanitization** for all API endpoints
- **Audit Logs** with hash chain verification — the chain detects modification of a stored entry, not a chain recomputed by a writer with database access (set `EDB_AUDIT_KEY` for keyed hashes)
- **Prompt Injection Detection** for AI/ebot queries
