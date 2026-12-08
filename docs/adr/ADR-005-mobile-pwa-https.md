# ADR-005 — Venom mobile PWA over private HTTPS

Accepted design, 2026-12-08. Verified in a local Full/dev installation. Availability in a release depends on its Web and transport code.

## Context

The mobile entry needs the same Chat 2.0 and Pilot as the existing Venom
installation. Pilot reads and changes Smart Life devices. The phone can also
send Health Connect data through Life Dashboard, using a distinct sender
identity and synchronization queue.

## Decision

1. Serve the PWA from the existing Full Venom Web. Its manifest opens `/chat2`
   when Chat 2.0 is enabled and `/` otherwise. The installed app uses standalone
   display and works online. The existing Web, API, model runtimes and server
   history remain shared. Validate HTTPS independently of the reserved
   `prod` environment.
2. Terminate TLS at a private LAN reverse proxy and preserve the browser's
   `Host` and `Origin`. UI, API calls and streams use the same HTTPS origin.
   The proxy forwards to the existing Web on loopback. Keep the API bind
   private and scope LAN exposure to the selected private interface and subnet.
3. For a verified shared entry, use the exact configured operator origin for
   the request host and port. Use distinct authorities for HTTP and HTTPS.
   This lets a valid HTTPS request pass same-origin validation when the
   internal hop is HTTP. Keep the operator policy, environment mutation
   guards and localhost-only administration. Update Venom core before
   qualifying the paired Smart Life change over HTTPS.
4. Keep Health Connect ingestion on a separate HTTPS listener. Life Dashboard
   signs each webhook payload with HMAC and trusts the receiver certificate
   separately from the browser's PWA trust. The receiver writes to the
   environment's activity store. Pilot reads that store through the panel API.

## Consequences and acceptance

A single Venom instance serves PC and phone. HTTPS and the activity receiver
have separate certificates and failure modes. If Pilot lists devices but a
command returns `403 same_origin_required`, check the panel origin and
forwarded host. If the activity window is empty, compare the last measurement,
last phone synchronization and last panel read. A signed test ping validates
the receiver without storing measurements.

Local acceptance covered the phone's Pilot and a Health Connect import visible
in the 24-hour view. Complete queue replay after downtime, scheduled sync after
restart and broader mobile installation coverage remain separate acceptance
items.

[Operator guide](../STUDIO.md#pilot-on-a-phone-as-a-pwa) ·
[LAN transport contract](../HTTP_LAN_ACCESS.md#https-for-the-pwa-and-pilot) ·
[Polish ADR](../PL/adr/ADR-005-mobile-pwa-https.md)
