# Security policy

## Supported versions

Security fixes go into the latest version only.

## Report a vulnerability

Do not open a public issue for a security problem.
Use the private vulnerability report of GitHub:

1. Go to the **Security** tab of the repository.
2. Click **Report a vulnerability**.
3. Give the steps that cause the problem.
4. Give the Bermuda version (`bermuda --version`).

The maintainer will reply as quickly as possible.

## Scope

- `bermuda-gui` starts a web server on `127.0.0.1` only. The server accepts a request only
  when its `Host` header is `127.0.0.1`, `localhost` or `::1`. It accepts only JSON in `POST` requests.
  A problem that lets a different website or computer control this server is in scope.
- Bermuda sends requests only to Google Flights.
- Bermuda keeps pages from Google in `~/.cache/bermuda/`. It does not keep passwords or
  payment data.
