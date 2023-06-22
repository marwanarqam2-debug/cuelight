# Security

Cuelight is a local, single-operator CLI. It makes no network calls,
has no runtime dependencies beyond the Python standard library, and
stores everything in one SQLite file created with `0600`
permissions. Exports and backups are also written `0600` and refuse
to overwrite unless forced.

## Trust model

`--actor` is a self-declared name recorded in the append-only audit
trail; it is an accountability label, not authentication. Anyone who
can run the CLI against the database file can perform any mutation,
so protect the file with filesystem permissions and treat shell
access to the host as full access to the house's records. There are
no passwords, tokens or secrets to leak, and none should be put in
notes fields.

## Input handling

All values crossing the CLI boundary are validated and normalised
before they reach SQL, and every query is parameterised. Imports
validate table and column names against the export schema and run
inside a transaction that rolls back on any error.

## Reporting

Report suspected vulnerabilities privately to the maintainer via the
repository's issue tracker security contact rather than a public
issue. Supported versions: the latest release.
