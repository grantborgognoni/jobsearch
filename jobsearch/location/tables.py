"""The places the location rules know, and the patterns that find them in text.

The United States is covered fully. Other countries are known by name, by ISO
code where the context shows a code is meant, and by their major cities.
"""

import re

from jobsearch.model import name_key

# fmt: off
STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia",
    "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}

PROVINCES = {
    "AB": "Alberta", "BC": "British Columbia", "MB": "Manitoba", "NB": "New Brunswick",
    "NL": "Newfoundland and Labrador", "NS": "Nova Scotia", "NT": "Northwest Territories",
    "NU": "Nunavut", "ON": "Ontario", "PE": "Prince Edward Island", "QC": "Quebec",
    "SK": "Saskatchewan", "YT": "Yukon",
}
# fmt: on

# Which country each state or province code belongs to. The two sets of codes
# don't overlap, so one table serves both.
REGION_COUNTRY = {code: "US" for code in STATES} | {code: "CA" for code in PROVINCES}

# Major US metro areas: the name used in notes, the states they span (first is
# the main one), and the city names and nicknames that point to them. Kept to
# large job markets on purpose. A city that isn't listed still works: the user
# can name it in `metros` and it's matched by name.
# fmt: off
METROS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "San Francisco Bay Area": (("CA",), (
        "san francisco bay area", "bay area", "sf bay area", "sfba", "san francisco",
        "south san francisco", "oakland", "berkeley", "emeryville", "san jose", "palo alto",
        "mountain view", "menlo park", "sunnyvale", "santa clara", "cupertino", "redwood city",
        "redwood shores", "san mateo", "foster city", "burlingame", "san bruno", "fremont",
        "milpitas", "los gatos", "walnut creek", "pleasanton", "silicon valley",
    )),
    "New York City": (("NY", "NJ", "CT"), (
        "new york city", "new york", "nyc", "manhattan", "brooklyn", "queens", "bronx",
        "staten island", "long island city", "jersey city", "hoboken", "newark", "stamford",
        "white plains", "yonkers",
    )),
    "Los Angeles": (("CA",), (
        "los angeles", "greater los angeles", "santa monica", "culver city", "pasadena",
        "burbank", "glendale", "long beach", "el segundo", "playa vista", "venice", "irvine",
        "costa mesa", "newport beach", "orange county",
    )),
    "San Diego": (("CA",), ("san diego", "la jolla", "carlsbad")),
    "Sacramento": (("CA",), ("sacramento",)),
    "Seattle": (("WA",), ("seattle", "bellevue", "redmond", "kirkland", "tacoma", "everett")),
    "Portland": (("OR", "WA"), ("portland", "beaverton", "hillsboro")),
    "Boston": (("MA",), (
        "boston", "greater boston", "cambridge", "somerville", "waltham", "burlington",
    )),
    "Washington DC": (("DC", "VA", "MD"), (
        "washington dc", "washington d c", "district of columbia", "arlington", "alexandria",
        "reston", "mclean", "tysons", "herndon", "bethesda", "rockville", "silver spring",
    )),
    "Baltimore": (("MD",), ("baltimore",)),
    "Philadelphia": (("PA", "NJ"), ("philadelphia", "philly")),
    "Pittsburgh": (("PA",), ("pittsburgh",)),
    "Chicago": (("IL",), ("chicago", "evanston")),
    "Detroit": (("MI",), ("detroit", "ann arbor")),
    "Minneapolis-St. Paul": (("MN",), ("minneapolis", "st paul", "saint paul", "twin cities")),
    "Columbus": (("OH",), ("columbus",)),
    "Indianapolis": (("IN",), ("indianapolis",)),
    "Kansas City": (("MO", "KS"), ("kansas city", "overland park")),
    "St. Louis": (("MO",), ("st louis", "saint louis")),
    "Nashville": (("TN",), ("nashville",)),
    "Atlanta": (("GA",), ("atlanta", "alpharetta")),
    "Charlotte": (("NC",), ("charlotte",)),
    "Raleigh-Durham": (("NC",), (
        "raleigh", "durham", "research triangle", "research triangle park", "chapel hill", "cary",
    )),
    "Miami": (("FL",), ("miami", "fort lauderdale", "boca raton", "south florida")),
    "Tampa": (("FL",), ("tampa", "st petersburg")),
    "Orlando": (("FL",), ("orlando",)),
    "Austin": (("TX",), ("austin", "round rock")),
    "Dallas-Fort Worth": (("TX",), (
        "dallas", "fort worth", "dfw", "plano", "irving", "frisco", "richardson", "addison",
    )),
    "Houston": (("TX",), ("houston",)),
    "San Antonio": (("TX",), ("san antonio",)),
    "Denver": (("CO",), ("denver", "boulder", "broomfield", "englewood", "greenwood village")),
    "Phoenix": (("AZ",), ("phoenix", "scottsdale", "tempe", "chandler", "mesa")),
    "Salt Lake City": (("UT",), ("salt lake city", "slc", "lehi", "draper", "provo")),
    "Las Vegas": (("NV",), ("las vegas", "henderson")),
}
# fmt: on

# Short uppercase nicknames. Matched case-sensitively so that "la" or "sf" in
# ordinary words can't trigger them. "LA" is Louisiana after a comma, as in
# "New Orleans, LA", and Los Angeles otherwise.
METRO_NICKNAMES = {
    "SF": "San Francisco Bay Area",
    "NYC": "New York City",
    "LA": "Los Angeles",
    "DC": "Washington DC",
    "DFW": "Dallas-Fort Worth",
    "SLC": "Salt Lake City",
    "RTP": "Raleigh-Durham",
    "CHI": "Chicago",
    "ATL": "Atlanta",
    "BOS": "Boston",
    "PGH": "Pittsburgh",
    "PHX": "Phoenix",
}

# Other large US and Canadian cities, with their state or province. They're
# outside the metros above, so naming one places a role without making it one
# of the user's metros. Names shared by several well-known cities, such as
# Springfield or Columbia, are left out: a state after them still places them.
# fmt: off
CITY_REGIONS = {
    "buffalo": "NY", "rochester": "NY", "syracuse": "NY", "albany": "NY", "ithaca": "NY",
    "trenton": "NJ", "princeton": "NJ", "hartford": "CT", "new haven": "CT",
    "providence": "RI", "worcester": "MA", "harrisburg": "PA", "allentown": "PA",
    "scranton": "PA", "wilmington": "DE", "richmond": "VA", "norfolk": "VA",
    "virginia beach": "VA", "greensboro": "NC", "winston salem": "NC", "asheville": "NC",
    "savannah": "GA", "jacksonville": "FL", "tallahassee": "FL", "west palm beach": "FL",
    "sarasota": "FL", "pensacola": "FL", "huntsville": "AL", "new orleans": "LA",
    "baton rouge": "LA", "shreveport": "LA", "memphis": "TN", "knoxville": "TN",
    "chattanooga": "TN", "louisville": "KY", "cincinnati": "OH", "cleveland": "OH",
    "dayton": "OH", "toledo": "OH", "akron": "OH", "grand rapids": "MI", "lansing": "MI",
    "fort wayne": "IN", "milwaukee": "WI", "madison": "WI", "green bay": "WI",
    "champaign": "IL", "urbana": "IL", "peoria": "IL", "rockford": "IL", "des moines": "IA",
    "omaha": "NE", "wichita": "KS", "oklahoma city": "OK", "tulsa": "OK", "little rock": "AR",
    "bentonville": "AR", "el paso": "TX", "lubbock": "TX", "corpus christi": "TX", "waco": "TX",
    "college station": "TX", "mcallen": "TX", "albuquerque": "NM", "santa fe": "NM",
    "tucson": "AZ", "colorado springs": "CO", "fort collins": "CO", "ogden": "UT",
    "boise": "ID", "reno": "NV", "spokane": "WA", "eugene": "OR", "bend": "OR",
    "fresno": "CA", "bakersfield": "CA", "santa barbara": "CA", "san luis obispo": "CA",
    "riverside": "CA", "san bernardino": "CA", "stockton": "CA", "modesto": "CA",
    "santa cruz": "CA", "monterey": "CA", "palm springs": "CA", "fargo": "ND",
    "sioux falls": "SD", "billings": "MT", "bozeman": "MT", "missoula": "MT", "cheyenne": "WY",
    "duluth": "MN", "honolulu": "HI", "anchorage": "AK", "juneau": "AK", "fairbanks": "AK",
    "toronto": "ON", "ottawa": "ON", "waterloo": "ON", "kitchener": "ON", "mississauga": "ON",
    "markham": "ON", "montreal": "QC", "quebec city": "QC", "vancouver": "BC", "burnaby": "BC",
    "calgary": "AB", "edmonton": "AB", "winnipeg": "MB", "halifax": "NS", "saskatoon": "SK",
    "regina": "SK",
}
# fmt: on

# fmt: off
COUNTRIES = {
    # Full names, matched without regard to case.
    "united states": "US", "united states of america": "US", "usa": "US", "canada": "CA",
    "mexico": "MX", "united kingdom": "GB", "great britain": "GB", "britain": "GB",
    "england": "GB", "scotland": "GB", "wales": "GB", "northern ireland": "GB", "ireland": "IE",
    "germany": "DE", "deutschland": "DE", "france": "FR", "spain": "ES", "portugal": "PT",
    "italy": "IT", "netherlands": "NL", "the netherlands": "NL", "holland": "NL", "belgium": "BE",
    "luxembourg": "LU", "switzerland": "CH", "austria": "AT", "sweden": "SE", "norway": "NO",
    "denmark": "DK", "finland": "FI", "iceland": "IS", "poland": "PL", "czech republic": "CZ",
    "czechia": "CZ", "slovakia": "SK", "hungary": "HU", "romania": "RO", "bulgaria": "BG",
    "greece": "GR", "croatia": "HR", "serbia": "RS", "slovenia": "SI", "estonia": "EE",
    "latvia": "LV", "lithuania": "LT", "ukraine": "UA", "turkey": "TR", "turkiye": "TR",
    "cyprus": "CY", "malta": "MT", "israel": "IL", "united arab emirates": "AE", "uae": "AE",
    "saudi arabia": "SA", "qatar": "QA", "egypt": "EG", "morocco": "MA", "south africa": "ZA",
    "nigeria": "NG", "kenya": "KE", "ghana": "GH", "india": "IN", "singapore": "SG",
    "japan": "JP", "south korea": "KR", "korea": "KR", "china": "CN", "hong kong": "HK",
    "taiwan": "TW", "philippines": "PH", "vietnam": "VN", "indonesia": "ID", "malaysia": "MY",
    "thailand": "TH", "pakistan": "PK", "bangladesh": "BD", "sri lanka": "LK",
    "australia": "AU", "new zealand": "NZ", "brazil": "BR", "argentina": "AR",
    "colombia": "CO", "chile": "CL", "peru": "PE", "uruguay": "UY", "costa rica": "CR",
    "ecuador": "EC", "guatemala": "GT", "kuwait": "KW", "bahrain": "BH", "oman": "OM",
    "jordan": "JO", "lebanon": "LB", "cote d ivoire": "CI", "ivory coast": "CI", "rwanda": "RW",
    "uganda": "UG", "tanzania": "TZ", "ethiopia": "ET", "senegal": "SN", "cameroon": "CM",
    "tunisia": "TN", "algeria": "DZ", "belarus": "BY", "moldova": "MD", "armenia": "AM",
    "azerbaijan": "AZ", "kazakhstan": "KZ", "uzbekistan": "UZ", "nepal": "NP", "cambodia": "KH",
    "myanmar": "MM", "mongolia": "MN", "bolivia": "BO", "paraguay": "PY", "venezuela": "VE",
    "panama": "PA", "dominican republic": "DO", "jamaica": "JM", "honduras": "HN",
    "el salvador": "SV", "nicaragua": "NI", "bosnia and herzegovina": "BA", "bosnia": "BA",
    "albania": "AL", "north macedonia": "MK", "montenegro": "ME", "kosovo": "XK",
}
# fmt: on
# Abbreviations that always mean a country, matched only in capitals so "us"
# in "join us" isn't one.
COUNTRY_ABBREVIATIONS = {"US": "US", "USA": "US", "UK": "GB", "GB": "GB", "UAE": "AE"}
# ISO codes, also in capitals, count only where a code is plainly meant: on
# their own between separators, as in "CN - Guangzhou" or "Paris, FR", so
# "IT" in "IT Support" isn't Italy. Where a code is also a state or province,
# as "CA" or "IN" are, the rest of the text decides which is meant.
# fmt: off
ISO_CODES = {code: code for code in set(COUNTRIES.values())} | {
    "CAN": "CA", "MEX": "MX", "GBR": "GB", "IRL": "IE", "DEU": "DE", "FRA": "FR",
    "ESP": "ES", "PRT": "PT", "ITA": "IT", "NLD": "NL", "POL": "PL", "IND": "IN",
    "JPN": "JP", "SGP": "SG", "AUS": "AU", "BRA": "BR", "ARG": "AR", "COL": "CO",
}
# fmt: on
# Every country code the tables know.
KNOWN_COUNTRIES = frozenset(COUNTRIES.values())
_COUNTRY_NAMES: dict[str, str] = {"US": "US", "GB": "UK", "AE": "UAE"}
for _name, _code in COUNTRIES.items():
    _COUNTRY_NAMES.setdefault(_code, _name.title())


def country_name(code: str) -> str:
    """A name for notes, such as "Canada" for "CA", which could be read as California."""
    return _COUNTRY_NAMES.get(code, code)


# fmt: off
_EUROPE = frozenset({
    "AT", "BE", "BG", "CH", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GB", "GR", "HR",
    "HU", "IE", "IS", "IT", "LT", "LU", "LV", "MT", "NL", "NO", "PL", "PT", "RO", "RS", "SE",
    "SI", "SK", "UA", "BY", "MD", "BA", "AL", "MK", "ME", "XK",
})
_EU = _EUROPE - {"GB", "CH", "NO", "IS", "UA", "RS", "BY", "MD", "BA", "AL", "MK", "ME", "XK"}
_MIDDLE_EAST_AFRICA = frozenset({
    "IL", "TR", "AE", "SA", "QA", "EG", "MA", "ZA", "NG", "KE", "GH", "KW", "BH", "OM", "JO",
    "LB", "CI", "RW", "UG", "TZ", "ET", "SN", "CM", "TN", "DZ", "AM", "AZ",
})
_APAC = frozenset({
    "AU", "BD", "CN", "HK", "ID", "IN", "JP", "KR", "LK", "MY", "NZ", "PH", "PK", "SG", "TH",
    "TW", "VN", "KZ", "UZ", "NP", "KH", "MM", "MN",
})
_LATAM = frozenset({
    "AR", "BR", "CL", "CO", "CR", "EC", "GT", "MX", "PE", "UY", "BO", "PY", "VE", "PA", "DO",
    "JM", "HN", "SV", "NI",
})
_NORTH_AMERICA = frozenset({"US", "CA", "MX"})
# fmt: on

# Groups of countries that postings name as a remote scope.
GROUPS = {
    "emea": ("EMEA", _EUROPE | _MIDDLE_EAST_AFRICA),
    "europe": ("Europe", _EUROPE),
    "eu": ("EU", _EU),
    "european union": ("EU", _EU),
    "apac": ("APAC", _APAC),
    "asia pacific": ("APAC", _APAC),
    "asia": ("Asia", _APAC - {"AU", "NZ"}),
    "latam": ("LATAM", _LATAM),
    "latin america": ("LATAM", _LATAM),
    "south america": (
        "South America",
        _LATAM - {"MX", "CR", "GT", "PA", "DO", "JM", "HN", "SV", "NI"},
    ),
    "north america": ("North America", _NORTH_AMERICA),
    "americas": ("the Americas", _NORTH_AMERICA | _LATAM),
    "amer": ("the Americas", _NORTH_AMERICA | _LATAM),
}

# Parts of the US that postings name, as in "Remote - Mid-Atlantic". Their
# edges vary from one employer to the next, so these are the common readings.
_NEW_ENGLAND = frozenset({"CT", "ME", "MA", "NH", "RI", "VT"})
US_AREAS = {
    "new england": ("New England", _NEW_ENGLAND),
    "northeast": ("the Northeast", _NEW_ENGLAND | {"NY", "NJ", "PA"}),
    "mid atlantic": ("the Mid-Atlantic", frozenset({"NY", "NJ", "PA", "DE", "MD", "DC", "VA"})),
    "southeast": (
        "the Southeast",
        frozenset({"AL", "AR", "FL", "GA", "KY", "LA", "MS", "NC", "SC", "TN", "VA", "WV"}),
    ),
    "midwest": (
        "the Midwest",
        frozenset({"IL", "IN", "IA", "KS", "MI", "MN", "MO", "NE", "ND", "OH", "SD", "WI"}),
    ),
    "southwest": ("the Southwest", frozenset({"AZ", "NM", "OK", "TX"})),
    "pacific northwest": ("the Pacific Northwest", frozenset({"WA", "OR", "ID"})),
    "west coast": ("the West Coast", frozenset({"CA", "OR", "WA"})),
    "east coast": (
        "the East Coast",
        _NEW_ENGLAND | {"NY", "NJ", "PA", "DE", "MD", "DC", "VA", "NC", "SC", "GA", "FL"},
    ),
}
_WORLDWIDE = ("anywhere", "worldwide", "global", "globally", "international", "any location")

# Major cities outside the US and Canada, so "London" or "Berlin" alone place
# a role. No table covers the world: a city that isn't here makes the verdict
# uncertain rather than wrong.
# fmt: off
FOREIGN_CITIES = {
    "london": "GB", "manchester": "GB", "edinburgh": "GB", "leeds": "GB", "glasgow": "GB",
    "belfast": "GB", "cardiff": "GB", "dublin": "IE", "cork": "IE", "galway": "IE",
    "berlin": "DE", "munich": "DE", "hamburg": "DE", "frankfurt": "DE", "cologne": "DE",
    "stuttgart": "DE", "dusseldorf": "DE", "leipzig": "DE", "nuremberg": "DE", "paris": "FR",
    "lyon": "FR", "marseille": "FR", "toulouse": "FR", "bordeaux": "FR", "lille": "FR",
    "nantes": "FR", "amsterdam": "NL", "rotterdam": "NL", "utrecht": "NL", "eindhoven": "NL",
    "the hague": "NL", "madrid": "ES", "barcelona": "ES", "valencia": "ES", "seville": "ES",
    "malaga": "ES", "bilbao": "ES", "lisbon": "PT", "porto": "PT", "milan": "IT", "rome": "IT",
    "turin": "IT", "bologna": "IT", "warsaw": "PL", "krakow": "PL", "wroclaw": "PL",
    "gdansk": "PL", "poznan": "PL", "prague": "CZ", "brno": "CZ", "bratislava": "SK",
    "vienna": "AT", "graz": "AT", "zurich": "CH", "geneva": "CH", "basel": "CH",
    "lausanne": "CH", "bern": "CH", "stockholm": "SE", "gothenburg": "SE", "malmo": "SE",
    "oslo": "NO", "bergen": "NO", "copenhagen": "DK", "aarhus": "DK", "helsinki": "FI",
    "espoo": "FI", "tampere": "FI", "brussels": "BE", "antwerp": "BE", "ghent": "BE",
    "luxembourg": "LU", "tallinn": "EE", "riga": "LV", "vilnius": "LT", "kaunas": "LT",
    "bucharest": "RO", "cluj napoca": "RO", "cluj": "RO", "iasi": "RO", "budapest": "HU",
    "sofia": "BG", "zagreb": "HR", "belgrade": "RS", "ljubljana": "SI", "athens": "GR",
    "kyiv": "UA", "kiev": "UA", "lviv": "UA", "kharkiv": "UA", "istanbul": "TR",
    "ankara": "TR", "tel aviv": "IL", "jerusalem": "IL", "haifa": "IL", "herzliya": "IL",
    "dubai": "AE", "abu dhabi": "AE", "riyadh": "SA", "jeddah": "SA", "doha": "QA",
    "cairo": "EG", "cape town": "ZA", "johannesburg": "ZA", "lagos": "NG", "nairobi": "KE",
    "accra": "GH", "mexico city": "MX", "guadalajara": "MX", "monterrey": "MX",
    "queretaro": "MX", "tijuana": "MX", "sao paulo": "BR", "rio de janeiro": "BR",
    "belo horizonte": "BR", "curitiba": "BR", "porto alegre": "BR", "florianopolis": "BR",
    "recife": "BR", "brasilia": "BR", "campinas": "BR", "buenos aires": "AR", "cordoba": "AR",
    "rosario": "AR", "bogota": "CO", "medellin": "CO", "cali": "CO", "barranquilla": "CO",
    "santiago": "CL", "lima": "PE", "montevideo": "UY", "quito": "EC", "guatemala city": "GT",
    "bangalore": "IN", "bengaluru": "IN", "hyderabad": "IN", "pune": "IN", "mumbai": "IN",
    "new delhi": "IN", "delhi": "IN", "gurgaon": "IN", "gurugram": "IN", "noida": "IN",
    "chennai": "IN", "kolkata": "IN", "ahmedabad": "IN", "kochi": "IN", "jaipur": "IN",
    "chandigarh": "IN", "coimbatore": "IN", "thiruvananthapuram": "IN", "karachi": "PK",
    "lahore": "PK", "islamabad": "PK", "dhaka": "BD", "colombo": "LK", "tokyo": "JP",
    "osaka": "JP", "kyoto": "JP", "fukuoka": "JP", "nagoya": "JP", "yokohama": "JP",
    "seoul": "KR", "busan": "KR", "pangyo": "KR", "beijing": "CN", "shanghai": "CN",
    "shenzhen": "CN", "guangzhou": "CN", "hangzhou": "CN", "chengdu": "CN", "wuhan": "CN",
    "nanjing": "CN", "suzhou": "CN", "hong kong": "HK", "taipei": "TW", "hsinchu": "TW",
    "taichung": "TW", "singapore": "SG", "kuala lumpur": "MY", "penang": "MY",
    "bangkok": "TH", "ho chi minh city": "VN", "hanoi": "VN", "da nang": "VN",
    "manila": "PH", "makati": "PH", "taguig": "PH", "cebu": "PH", "jakarta": "ID",
    "bandung": "ID", "surabaya": "ID", "sydney": "AU", "melbourne": "AU", "brisbane": "AU",
    "perth": "AU", "adelaide": "AU", "canberra": "AU", "auckland": "NZ", "wellington": "NZ",
    "christchurch": "NZ", "reykjavik": "IS", "kuwait city": "KW", "manama": "BH",
    "muscat": "OM", "amman": "JO", "beirut": "LB", "abidjan": "CI", "kigali": "RW",
    "kampala": "UG", "dar es salaam": "TZ", "addis ababa": "ET", "dakar": "SN", "tunis": "TN",
    "algiers": "DZ", "minsk": "BY", "chisinau": "MD", "yerevan": "AM", "baku": "AZ",
    "almaty": "KZ", "astana": "KZ", "tashkent": "UZ", "kathmandu": "NP", "phnom penh": "KH",
    "caracas": "VE", "santo domingo": "DO", "san salvador": "SV", "tegucigalpa": "HN",
    "sarajevo": "BA", "tirana": "AL", "skopje": "MK",
}
# fmt: on

ALIAS_TO_METRO = {alias: name for name, (_, aliases) in METROS.items() for alias in aliases}
REGION_NAMES = {name_key(name): code for code, name in (STATES | PROVINCES).items()}
# State names that are also metro aliases, such as "New York". After a comma,
# as in "Buffalo, New York", they name the state.
STATE_ALIASES = {name: code for name, code in REGION_NAMES.items() if name in ALIAS_TO_METRO}


def _alternation(words) -> str:
    # Longest first, so "new york city" wins over "new york".
    return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))


METRO_RE = re.compile(rf"\b(?:{_alternation(ALIAS_TO_METRO)})\b")
CITY_RE = re.compile(rf"\b(?:{_alternation(CITY_REGIONS)})\b")
FOREIGN_RE = re.compile(rf"\b(?:{_alternation(FOREIGN_CITIES)})\b")
GROUP_RE = re.compile(rf"\b(?:{_alternation(GROUPS)})\b")
AREA_RE = re.compile(rf"\b(?:{_alternation(US_AREAS)})\b")
COUNTRY_RE = re.compile(rf"\b(?:{_alternation(COUNTRIES)})\b")
REGION_NAME_RE = re.compile(rf"\b(?:{_alternation(REGION_NAMES)})\b")
WORLDWIDE_RE = re.compile(rf"\b(?:{_alternation(_WORLDWIDE)})\b")
CAPS_RE = re.compile(r"(?<![A-Za-z])[A-Z]{2,3}(?![A-Za-z])")
STATE_NAME_RE = re.compile(rf"(?i)\b(?:{_alternation(STATE_ALIASES)})\b(?!\s+city)")
TITLE_CODE_RE = re.compile(r"(,\s*)([A-Z][a-z])(?=\s*(?:,|$|\s(?:[A-Z]{2,3}|United)\b))")
# "Continental US", "the lower 48": the whole country except Alaska and Hawaii.
CONTIGUOUS_RE = re.compile(r"\b(?:continental|contiguous|lower 48|mainland)\b")

REMOTE_RE = re.compile(
    r"\b(?:remote|anywhere|distributed|work from home|wfh|telecommute|home based|virtual)\b"
)
HYBRID_RE = re.compile(r"\bhybrid\b")
ONSITE_RE = re.compile(r"\b(?:on ?site|in office|office based|in person)\b")
EXCLUSION_RE = re.compile(
    r"\b(?:except|excluding|excludes?|excluded|exclusions?|"
    r"not (?:available|eligible|hiring|open)(?: (?:in|to|for))?|"
    r"(?:unable|not able) to (?:hire|employ)(?: in)?|"
    r"(?:cannot|can not|can t) (?:hire|employ)(?: in)?|outside(?: of)?)\b"
)
# Separators between places in one location string. A spaced slash splits, but
# "SF/NYC" doesn't need to: both cities are found within the one segment.
# Commas are handled separately, since "Austin, TX" is one place.
SEGMENT_SPLIT = re.compile(r"\s*(?:\||;|\n|\u2022|\u00b7|\s/\s)\s*|\s+or\s+")

# Words in a location that don't name a place. What's left after these and the
# recognized places is taken as a place the tables don't know, such as a small
# town. Time zones are here because "US, Eastern" says when, not where.
# fmt: off
NOISE = frozenset({
    "remote", "hybrid", "onsite", "on", "site", "office", "offices", "in", "person", "based",
    "home", "work", "from", "wfh", "virtual", "telecommute", "distributed", "friendly", "first",
    "optional", "flexible", "flex", "hq", "headquarters", "hub", "campus", "metro", "metropolitan",
    "area", "areas", "region", "regions", "greater", "city", "county", "state", "states",
    "country", "countries", "only", "and", "or", "the", "of", "to", "for", "at", "within", "any",
    "all", "near", "nearby", "commutable", "commute", "distance", "time", "zone", "zones",
    "timezone", "est", "edt", "cst", "cdt", "mst", "mdt", "pst", "pdt", "et", "ct", "pt", "gmt",
    "utc", "cet", "eastern", "central", "mountain", "pacific", "standard", "east", "west", "north",
    "south", "northern", "southern", "western", "plus", "continental", "contiguous", "mainland",
    "lower", "ok", "intl", "ww", "global", "locations", "location", "multiple", "various",
    "several", "other", "team", "open", "not", "hiring", "available", "eligible", "except",
    "excluding", "excluded", "exclude", "excludes", "outside", "reside", "residents", "resident",
    "living", "must", "be", "candidates", "required", "preferred", "street", "st", "suite", "ave",
    "avenue", "road", "rd", "blvd", "floor", "building", "bldg",
})
# fmt: on
