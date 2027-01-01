# Security policy

## Reporting a vulnerability

Please report it privately rather than in a public issue:
**[report a vulnerability](https://github.com/davhodg/pycangui/security/advisories/new)**,
which is also under the repository's *Security* tab.

Say what you found, how to make it happen, and which version or commit you
were running -- *Help > About pycangui* has a box to copy that from.

Every report is read and answered as soon as possible. The fix and the
advisory are published together, and you are credited in the advisory unless
you would rather not be.

## Versions that get fixes

The latest release and `master`. Older releases are not patched: upgrading
is the fix.

## What to report

A way for someone else to run code, read or write files, or send onto a network or a bus
through pycangui without your say: from a file meant to be data (a DBC, EDS, A2L, log or
firmware image), from another user on the same computer, or by a plugin installed although it
does not match its list's checksum.

pycangui goes online only when asked: *Help > Check for updates*, *Check for plugins* and
installing one in *Install and manage plugins*, installing with pip the MDF reader or what a
plugin needs, and opening a web page you chose.

It sends and receives over UDP multicast when you connect a `udp_multicast` channel or choose
signals to send to pyscopegui. That stays on this computer unless you choose *Local network* in
*Tools > Settings > UDP multicast*. Then every computer on the same network segment can hear it,
and can send frames in. *Off* stops it altogether.

It also uses the network for an adapter that is on one: choosing the `cansub` interface looks for
CANsubs by mDNS, and `socketcand` connects to the address you give.

Any other use of the network is a fault to report.

Workspaces, hook files, scripts and plugins are code, and run as code: that is by design.
