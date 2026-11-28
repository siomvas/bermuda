"""The time zone of each airport, for the calendar file of a trip (see the module ``share``).

Google Flights gives the local time of each takeoff and landing, but not the time zone. A calendar must know the
time zone, else an alarm can ring at the wrong time. Thus Bermuda finds the IANA time zone (for example
``Europe/London``) of an airport from a small table, and Python's ``zoneinfo`` gives the rules of that zone.
Bermuda adds no package for this.

How Bermuda finds the time zone of an airport:

1. ``AIRPORT_ZONES``: some airports have a zone that is different from the zone of their country. For example, the
   Canary Islands (Spain), the Azores and Madeira (Portugal). This table also has the large airports of the
   countries with more than one time zone, for example the USA, Canada, Russia, Australia, Brazil and Mexico.
2. ``COUNTRY_ZONES``: the zone of the country of the airport. Most countries have one time zone. All the countries
   of the hub zones (``zones.json``) are in this table.
3. Else, the zone is not known. Then the calendar file uses the local time "as on the ticket" (floating time,
   RFC 5545), and the event tells the user.

Source of ``COUNTRY_ZONES``: the file ``zone.tab`` of the tz database 2026f. A country with one zone in that file has
that zone. Some countries have more than one zone in ``zone.tab``, but the zones have the same rules from 2026
(Argentina, Cyprus, Germany, Kazakhstan, Malaysia, the Marshall Islands, Palestine, Uzbekistan): one zone is
sufficient. For Spain, Portugal, Chile, Ecuador, New Zealand, Ukraine, Papua New Guinea, French Polynesia and
Greenland, the table has the zone of the mainland or the main islands, and ``AIRPORT_ZONES`` has the other
airports. China has one official time (Asia/Shanghai): the flight times of Urumqi are in that time too.
The countries with large differences in the country (for example the USA) have no zone in ``COUNTRY_ZONES``.

``zoneinfo`` reads the zone rules from the operating system. Windows has no such data: there, install the package
``tzdata`` (``pip install tzdata``). Without the data, Bermuda uses the floating time for all flights.
"""

from __future__ import annotations

from functools import cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .airports import country_of

# Country code (ISO 3166-1) and its time zone.
_COUNTRY_RAW = """
AD:Europe/Andorra AE:Asia/Dubai AF:Asia/Kabul AG:America/Antigua AI:America/Anguilla AL:Europe/Tirane
AM:Asia/Yerevan AO:Africa/Luanda AR:America/Argentina/Buenos_Aires AS:Pacific/Pago_Pago AT:Europe/Vienna
AW:America/Aruba AZ:Asia/Baku BA:Europe/Sarajevo BB:America/Barbados BD:Asia/Dhaka BE:Europe/Brussels
BF:Africa/Ouagadougou BG:Europe/Sofia BH:Asia/Bahrain BI:Africa/Bujumbura BJ:Africa/Porto-Novo
BL:America/St_Barthelemy BM:Atlantic/Bermuda BN:Asia/Brunei BO:America/La_Paz BQ:America/Kralendijk
BS:America/Nassau BT:Asia/Thimphu BW:Africa/Gaborone BY:Europe/Minsk BZ:America/Belize CC:Indian/Cocos
CF:Africa/Bangui CG:Africa/Brazzaville CH:Europe/Zurich CI:Africa/Abidjan CK:Pacific/Rarotonga CL:America/Santiago
CM:Africa/Douala CN:Asia/Shanghai CO:America/Bogota CR:America/Costa_Rica CU:America/Havana CV:Atlantic/Cape_Verde
CW:America/Curacao CX:Indian/Christmas CY:Asia/Nicosia CZ:Europe/Prague DE:Europe/Berlin DJ:Africa/Djibouti
DK:Europe/Copenhagen DM:America/Dominica DO:America/Santo_Domingo DZ:Africa/Algiers EC:America/Guayaquil
EE:Europe/Tallinn EG:Africa/Cairo EH:Africa/El_Aaiun ER:Africa/Asmara ES:Europe/Madrid ET:Africa/Addis_Ababa
FI:Europe/Helsinki FJ:Pacific/Fiji FK:Atlantic/Stanley FO:Atlantic/Faroe FR:Europe/Paris GA:Africa/Libreville
GB:Europe/London GD:America/Grenada GE:Asia/Tbilisi GF:America/Cayenne GG:Europe/Guernsey GH:Africa/Accra
GI:Europe/Gibraltar GL:America/Nuuk GM:Africa/Banjul GN:Africa/Conakry GP:America/Guadeloupe GQ:Africa/Malabo
GR:Europe/Athens GS:Atlantic/South_Georgia GT:America/Guatemala GU:Pacific/Guam GW:Africa/Bissau GY:America/Guyana
HK:Asia/Hong_Kong HN:America/Tegucigalpa HR:Europe/Zagreb HT:America/Port-au-Prince HU:Europe/Budapest
IE:Europe/Dublin IL:Asia/Jerusalem IM:Europe/Isle_of_Man IN:Asia/Kolkata IO:Indian/Chagos IQ:Asia/Baghdad
IR:Asia/Tehran IS:Atlantic/Reykjavik IT:Europe/Rome JE:Europe/Jersey JM:America/Jamaica JO:Asia/Amman JP:Asia/Tokyo
KE:Africa/Nairobi KG:Asia/Bishkek KH:Asia/Phnom_Penh KM:Indian/Comoro KN:America/St_Kitts KP:Asia/Pyongyang
KR:Asia/Seoul KW:Asia/Kuwait KY:America/Cayman KZ:Asia/Almaty LA:Asia/Vientiane LB:Asia/Beirut LC:America/St_Lucia
LI:Europe/Vaduz LK:Asia/Colombo LR:Africa/Monrovia LS:Africa/Maseru LT:Europe/Vilnius LU:Europe/Luxembourg
LV:Europe/Riga LY:Africa/Tripoli MA:Africa/Casablanca MC:Europe/Monaco MD:Europe/Chisinau ME:Europe/Podgorica
MF:America/Marigot MG:Indian/Antananarivo MH:Pacific/Majuro MK:Europe/Skopje ML:Africa/Bamako MM:Asia/Yangon
MO:Asia/Macau MP:Pacific/Saipan MQ:America/Martinique MR:Africa/Nouakchott MS:America/Montserrat MT:Europe/Malta
MU:Indian/Mauritius MV:Indian/Maldives MW:Africa/Blantyre MY:Asia/Kuala_Lumpur MZ:Africa/Maputo NA:Africa/Windhoek
NC:Pacific/Noumea NE:Africa/Niamey NF:Pacific/Norfolk NG:Africa/Lagos NI:America/Managua NL:Europe/Amsterdam
NO:Europe/Oslo NP:Asia/Kathmandu NR:Pacific/Nauru NU:Pacific/Niue NZ:Pacific/Auckland OM:Asia/Muscat
PA:America/Panama PE:America/Lima PF:Pacific/Tahiti PG:Pacific/Port_Moresby PH:Asia/Manila PK:Asia/Karachi
PL:Europe/Warsaw PM:America/Miquelon PN:Pacific/Pitcairn PR:America/Puerto_Rico PS:Asia/Gaza PT:Europe/Lisbon
PW:Pacific/Palau PY:America/Asuncion QA:Asia/Qatar RE:Indian/Reunion RO:Europe/Bucharest RS:Europe/Belgrade
RW:Africa/Kigali SA:Asia/Riyadh SB:Pacific/Guadalcanal SC:Indian/Mahe SD:Africa/Khartoum SE:Europe/Stockholm
SG:Asia/Singapore SH:Atlantic/St_Helena SI:Europe/Ljubljana SK:Europe/Bratislava SL:Africa/Freetown
SM:Europe/San_Marino SN:Africa/Dakar SO:Africa/Mogadishu SR:America/Paramaribo SS:Africa/Juba ST:Africa/Sao_Tome
SV:America/El_Salvador SX:America/Lower_Princes SY:Asia/Damascus SZ:Africa/Mbabane TC:America/Grand_Turk
TD:Africa/Ndjamena TF:Indian/Kerguelen TG:Africa/Lome TH:Asia/Bangkok TJ:Asia/Dushanbe TK:Pacific/Fakaofo
TL:Asia/Dili TM:Asia/Ashgabat TN:Africa/Tunis TO:Pacific/Tongatapu TR:Europe/Istanbul TT:America/Port_of_Spain
TV:Pacific/Funafuti TW:Asia/Taipei TZ:Africa/Dar_es_Salaam UA:Europe/Kyiv UG:Africa/Kampala UY:America/Montevideo
UZ:Asia/Tashkent VA:Europe/Vatican VC:America/St_Vincent VE:America/Caracas VG:America/Tortola VI:America/St_Thomas
VN:Asia/Ho_Chi_Minh VU:Pacific/Efate WF:Pacific/Wallis WS:Pacific/Apia XK:Europe/Belgrade YE:Asia/Aden
YT:Indian/Mayotte ZA:Africa/Johannesburg ZM:Africa/Lusaka ZW:Africa/Harare
"""

# A time zone and its airports. First the airports with a zone that is not the zone in COUNTRY_ZONES, then the large
# airports (OurAirports size "large") of the countries that have no zone in COUNTRY_ZONES.
_AIRPORT_RAW = """
Atlantic/Canary: ACE FUE GMZ LPA SPC TFN TFS VDE
Africa/Ceuta: JCU MLN
Atlantic/Azores: CVU FLW GRW HOR PDL PIX SJZ SMA TER
Atlantic/Madeira: FNC PXO
Pacific/Easter: IPC
America/Punta_Arenas: BBA PNT PUQ
Pacific/Galapagos: GPS IBB SCY
Pacific/Chatham: CHT
Europe/Simferopol: SIP
Pacific/Bougainville: BUA KIE
Pacific/Marquesas: AUQ NHV UAH UAP
Pacific/Gambier: GMR
America/Scoresbysund: CNP OBY
America/New_York: ALB ATL BDL BOS BUF BWI CHS CLE CLT CMH CVG DCA DJT EWR FLL GSO IAD JAX JFK LGA MCO MIA MYR ORF PHL
  PIE PIT PVD PWM RDU RIC ROC RSW SAV SFB SRQ SYR TPA TYS
America/Detroit: DTW GRR
America/Indiana/Indianapolis: IND
America/Kentucky/Louisville: SDF
America/Chicago: AUS BHM BNA DAL DFW DSM HOU IAH MCI MDW MEM MKE MSP MSY OKC OMA ORD PNS SAT STL TUL
America/Denver: ABQ COS DEN ELP SLC
America/Boise: BOI
America/Phoenix: PHX TUS
America/Los_Angeles: BUR FAT GEG LAS LAX LGB OAK ONT PDX PSP RNO SAN SBD SEA SFO SJC SMF SNA
America/Anchorage: ANC
Pacific/Honolulu: HNL KOA LIH OGG
America/St_Johns: YYT
America/Halifax: YHZ
America/Toronto: YHM YOW YQB YQG YUL YYZ
America/Winnipeg: YWG
America/Regina: YXE
America/Edmonton: YEG YYC
America/Vancouver: YLW YVR YYJ
Europe/Kaliningrad: KGD
Europe/Moscow: AER DME GOJ GRV IAR KRR KZN LED MCX MMK MRV ROV SKX SVO VKO ZIA
Europe/Volgograd: VOG
Europe/Samara: KUF
Europe/Astrakhan: ASF
Europe/Saratov: GSV
Asia/Yekaterinburg: CEK MQF NJC PEE SGC SVX TJM UFA
Asia/Omsk: OMS
Asia/Novosibirsk: OVB
Asia/Barnaul: BAX
Asia/Tomsk: TOF
Asia/Novokuznetsk: KEJ
Asia/Krasnoyarsk: ABA KJA NSK
Asia/Irkutsk: IKT UUD
Asia/Chita: HTA
Asia/Yakutsk: YKS
Asia/Vladivostok: VVO
Asia/Sakhalin: UUS
Asia/Kamchatka: PKC
Australia/Perth: BME PER PHE
Australia/Darwin: DRW
Australia/Adelaide: ADL
Australia/Brisbane: BNE CNS MCY OOL WTB
Australia/Sydney: NTL SYD WSI
Australia/Melbourne: AVV MEL
Australia/Hobart: HBA
America/Sao_Paulo: BSB CGH CNF CWB FLN GIG GRU GYN IGU NVT POA SDU VCP VIX
America/Bahia: BPS SSA
America/Belem: BEL
America/Fortaleza: FOR JPA NAT SLZ
America/Recife: REC
America/Maceio: MCZ
America/Manaus: MAO
America/Boa_Vista: BVB
America/Cuiaba: CGB
America/Porto_Velho: PVH
America/Rio_Branco: RBR
America/Mexico_City: ACA AGU BJX GDL HUX MEX MLM NLU OAX PBC PVR QRO TLC VER VSA ZIH
America/Monterrey: MTY
America/Merida: MID
America/Chihuahua: CUU
America/Ciudad_Juarez: CJS
America/Cancun: CUN CZM TQO
America/Mazatlan: CUL LTO MZT SJD
America/Hermosillo: HMO
America/Tijuana: TIJ
Asia/Jakarta: BTH BTJ CGK HLP KNO PDG SOC SRG SUB YIA
Asia/Pontianak: PNK
Asia/Makassar: BDJ BPN DPS LOP MDC UPG
Asia/Jayapura: AMQ DJJ
Africa/Kinshasa: FIH
Africa/Lubumbashi: FBM FKI GOM
Asia/Ulaanbaatar: UBN ULN
Pacific/Tarawa: TRW
Pacific/Kiritimati: CXI
Pacific/Chuuk: TKK YAP
Pacific/Kosrae: KSA
"""


def _parse_countries(raw: str) -> dict[str, str]:
    return dict(token.split(":", 1) for token in raw.split())


def _parse_airports(raw: str) -> dict[str, str]:
    table: dict[str, str] = {}
    zone = ""
    for line in raw.strip().splitlines():
        if not line.startswith(" "):  # A new zone. A line that starts with spaces continues the list of airports.
            zone, line = line.split(":", 1)
        for code in line.split():
            table[code] = zone
    return table


COUNTRY_ZONES: dict[str, str] = _parse_countries(_COUNTRY_RAW)
AIRPORT_ZONES: dict[str, str] = _parse_airports(_AIRPORT_RAW)


def zone_name(airport: str) -> str | None:
    """Return the IANA time zone of an airport, for example "Europe/Rome" for BGY. None if Bermuda does not know it."""
    if airport in AIRPORT_ZONES:
        return AIRPORT_ZONES[airport]
    country = country_of(airport)
    return COUNTRY_ZONES.get(country) if country else None


@cache
def _zone(name: str) -> ZoneInfo | None:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):  # No time-zone data (for example, Windows without tzdata).
        return None


def airport_zone(airport: str) -> ZoneInfo | None:
    """Return the time zone of an airport with its rules, or None if Bermuda does not know the zone or its rules."""
    name = zone_name(airport)
    return _zone(name) if name else None
