# Airport and parcel status — 2026-10-05

Status persisted in `airport-parcels.sqlite3` for the 78 airports in the catalogue. The thresholds are 15, 30, 45 and 60 minutes. `Unique parcels` counts each parcel once even if it touches several isochrones of the airport.

| IATA | Country | Isochrones | Unique parcels | Status |
|---|---|---:|---:|---|
| TIA | Albania | 0/4 | 0 | Pending; no isochrones saved |
| COR | Argentina | 4/4 | 15 202 | Complete |
| EZE | Argentina | 4/4 | 39 452 | Complete |
| AVV | Australia | 0/4 | 0 | Extraction failed; no data |
| BNE | Australia | 4/4 | 29 442 | Complete |
| CNS | Australia | 4/4 | 4 355 | Complete |
| GLT | Australia | 4/4 | 3 401 | Complete |
| HBA | Australia | 4/4 | 5 238 | Complete |
| LST | Australia | 4/4 | 4 466 | Complete |
| MCY | Australia | 4/4 | 12 406 | Complete |
| MEL | Australia | 0/4 | 0 | Extraction failed; no data |
| MKY | Australia | 4/4 | 5 833 | Complete |
| OOL | Australia | 4/4 | 12 456 | Complete |
| ROK | Australia | 4/4 | 7 140 | Complete |
| SYD | Australia | 0/4 | 0 | Extraction failed; no data |
| TSV | Australia | 4/4 | 4 207 | Complete |
| BSB | Brazil | 0/4 | 0 | Pending; no isochrones saved |
| KTI | Country G | 4/4 | 0 | No active vector source |
| YCD | Canada | 4/4 | 5 726 | Complete |
| YKA | Canada | 4/4 | 3 093 | Complete |
| YLW | Canada | 4/4 | 5 671 | Complete |
| YQQ | Canada | 4/4 | 1 858 | Complete |
| YVR | Canada | 4/4 | 17 416 | Complete |
| YXS | Canada | 4/4 | 4 501 | Complete |
| YXX | Canada | 4/4 | 32 334 | Complete |
| YYJ | Canada | 4/4 | 4 230 | Complete |
| EOH | Colombia | 4/4 | 4 530 | Complete |
| EPU | Estonia | 4/4 | 9 746 | Complete |
| KDL | Estonia | 4/4 | 3 028 | Complete |
| TAY | Estonia | 4/4 | 13 796 | Complete |
| TLL | Estonia | 4/4 | 11 951 | Complete |
| URE | Estonia | 4/4 | 8 272 | Complete |
| ADD | Ethiopia | 4/4 | 0 | No active vector source |
| BOD | France | 4/4 | 54 569 | Complete |
| BVA | France | 4/4 | 37 004 | Complete |
| CDG | France | 4/4 | 52 051 | Complete |
| LYS | France | 4/4 | 65 850 | Complete |
| MRS | France | 4/4 | 24 022 | Complete |
| NCE | France | 4/4 | 21 659 | Complete |
| NTE | France | 4/4 | 53 683 | Complete |
| ORY | France | 4/4 | 70 315 | Last attempt failed; keeps previous data |
| TLS | France | 4/4 | 62 850 | Complete |
| TBS | Georgia | 4/4 | 0 | No active vector source |
| DEL | India | 0/4 | 0 | Pending; no isochrones saved |
| NMI | India | 4/4 | 0 | No active vector source |
| ALA | Kazakhstan | 0/4 | 0 | Pending; no isochrones saved |
| NQZ | Kazakhstan | 4/4 | 0 | No active vector source |
| LUX | Luxembourg | 4/4 | 18 883 | Complete |
| KUL | Country A | 4/4 | 0 | No active vector source |
| RMO | Moldova | 4/4 | 39 821 | Complete |
| CMN | Morocco | 4/4 | 0 | No active vector source |
| AMS | Netherlands | 4/4 | 48 280 | Complete |
| AKL | New Zealand | 4/4 | 12 450 | Complete |
| CHC | New Zealand | 4/4 | 8 508 | Complete |
| DUD | New Zealand | 4/4 | 6 487 | Complete |
| HLZ | New Zealand | 4/4 | 12 187 | Complete |
| NSN | New Zealand | 4/4 | 4 068 | Complete |
| WLG | New Zealand | 4/4 | 4 573 | Complete |
| ZQN | New Zealand | 4/4 | 1 665 | Complete |
| MCT | Oman | 0/4 | 0 | Pending; no isochrones saved |
| PTY | Panama | 4/4 | 6 244 | Complete |
| LIM | Peru | 0/4 | 0 | Pending; no isochrones saved |
| MNL | Country F | 4/4 | 0 | No active vector source |
| KGL | Rwanda | 4/4 | 13 999 | Complete |
| RUH | Saudi Arabia | 0/4 | 0 | Pending; no isochrones saved |
| SIN | Country C | 4/4 | 3 684 | Complete |
| CPT | South Africa | 4/4 | 13 012 | Complete |
| DUR | South Africa | 4/4 | 8 859 | Complete |
| JNB | South Africa | 4/4 | 25 830 | Complete |
| BKK | Country E | 4/4 | 0 | No active vector source |
| BUR | United States | 4/4 | 34 274 | Complete |
| LAX | United States | 4/4 | 33 521 | Complete |
| LGB | United States | 4/4 | 29 387 | Complete |
| MIA | United States | 4/4 | 8 224 | Complete |
| OPF | United States | 4/4 | 7 695 | Complete |
| MVD | Uruguay | 4/4 | 10 168 | Complete |
| TAS | Uzbekistan | 4/4 | 0 | No active vector source |
| SGN | Country B | 4/4 | 0 | No active vector source |

## Reading the status

- `Complete`: there are four persisted isochrones and a completed parcel extraction.
- `Last attempt failed; keeps previous data`: the last update did not finish, but did not erase the previous extraction (ORY).
- `No active vector source`: four isochrones were saved, but there is no active parcel source for that location.
- `Extraction failed; no data`: failed attempt with no isochrones or parcels published (SYD, MEL, AVV).
- `Pending; no isochrones saved`: no persisted contours; may require routing-origin validation before computing.

The database also contains the BUG site/project with saved parcels, which is not part of the 78 entries in the airport catalogue. Parcel zeros do not prove cadastral absence: they only mean there are no saved intersections from an enabled source.
