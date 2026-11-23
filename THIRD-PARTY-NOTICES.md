# Third-party code

## WEB PANEL PROXY

The XHTTP presets for the CDN way in of VPN Seller Node (`scripts/vpn-seller-node.py`,
functions `cdn_extra`, `cdn_server_xhttp`, the file-like paths in `CDN_SUFFIX` and the
Timeweb `/index.json` client path) are adapted from WEB PANEL PROXY 2.9.1, `wpp_cdn.py`:
https://github.com/POLESNIESOVETI12/web-panel-proxy

MIT License

Copyright (c) 2026 POLESNIESOVETI12

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## Operator networks (app/ru-operators.txt)

The table of Russian operators' networks is built from
[ip-location-db/asn](https://github.com/sapics/ip-location-db) (June 2026), which combines:

- the IP to ASN Lite database by [DB-IP](https://db-ip.com), licensed under
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/);
- the IP to AS Number data of [RouteViews](https://www.routeviews.org/routeviews/), CC BY 4.0;
- AS data of the [NRO](https://www.nro.net/), CC BY 4.0.

Changes: only the networks of five operators were kept (by the AS owner's name) and merged.
The admin page credits DB-IP with a link wherever it shows the result.
