"""Where music comes from: every country, its styles, and genre names such as
"Ugandan Reggae" that say both. Everything here works without the internet."""

import re
import time
import unicodedata

from .core import load_config, no_genre, save_config
from .db import catalog

# ISO code : country (also the crate's name) : the word before its genres
_ISO = """AF:Afghanistan:Afghan|AL:Albania:Albanian|DZ:Algeria:Algerian|AS:American Samoa:Samoan|AD:Andorra:Andorran
AO:Angola:Angolan|AI:Anguilla:Anguillan|AG:Antigua & Barbuda:Antiguan|AR:Argentina:Argentine|AM:Armenia:Armenian
AW:Aruba:Aruban|AU:Australia:Australian|AT:Austria:Austrian|AZ:Azerbaijan:Azerbaijani|BS:Bahamas:Bahamian
BH:Bahrain:Bahraini|BD:Bangladesh:Bangladeshi|BB:Barbados:Barbadian|BY:Belarus:Belarusian|BE:Belgium:Belgian
BZ:Belize:Belizean|BJ:Benin:Beninese|BM:Bermuda:Bermudian|BT:Bhutan:Bhutanese|BO:Bolivia:Bolivian
BA:Bosnia & Herzegovina:Bosnian|BW:Botswana:Botswana|BR:Brazil:Brazilian|VG:British Virgin Islands:Virgin Islands
BN:Brunei:Bruneian|BG:Bulgaria:Bulgarian|BF:Burkina Faso:Burkinabe|BI:Burundi:Burundian|KH:Cambodia:Cambodian
CM:Cameroon:Cameroonian|CA:Canada:Canadian|CV:Cape Verde:Cape Verdean|KY:Cayman Islands:Caymanian
CF:Central African Republic:Central African|TD:Chad:Chadian|CL:Chile:Chilean|CN:China:Chinese|CO:Colombia:Colombian
KM:Comoros:Comorian|CK:Cook Islands:Cook Islands|CR:Costa Rica:Costa Rican|CI:Côte d'Ivoire:Ivorian|HR:Croatia:Croatian
CU:Cuba:Cuban|CW:Curaçao:Curaçaoan|CY:Cyprus:Cypriot|CZ:Czechia:Czech|CD:DR Congo:Congolese|DK:Denmark:Danish
DJ:Djibouti:Djiboutian|DM:Dominica:Dominica|DO:Dominican Republic:Dominican|EC:Ecuador:Ecuadorian|EG:Egypt:Egyptian
SV:El Salvador:Salvadoran|GQ:Equatorial Guinea:Equatoguinean|ER:Eritrea:Eritrean|EE:Estonia:Estonian
SZ:Eswatini:Swazi|ET:Ethiopia:Ethiopian|FK:Falkland Islands:Falkland|FO:Faroe Islands:Faroese|FJ:Fiji:Fijian
FI:Finland:Finnish|FR:France:French|GF:French Guiana:French Guianese|PF:French Polynesia:Tahitian|GA:Gabon:Gabonese
GM:Gambia:Gambian|GE:Georgia:Georgian|DE:Germany:German|GH:Ghana:Ghana|GI:Gibraltar:Gibraltarian|GR:Greece:Greek
GL:Greenland:Greenlandic|GD:Grenada:Grenadian|GP:Guadeloupe:Guadeloupean|GU:Guam:Guamanian|GT:Guatemala:Guatemalan
GG:Guernsey:Guernsey|GN:Guinea:Guinean|GW:Guinea-Bissau:Bissau-Guinean|GY:Guyana:Guyanese|HT:Haiti:Haitian
HN:Honduras:Honduran|HK:Hong Kong:Hong Kong|HU:Hungary:Hungarian|IS:Iceland:Icelandic|IN:India:Indian
ID:Indonesia:Indonesian|IR:Iran:Iranian|IQ:Iraq:Iraqi|IE:Ireland:Irish|IM:Isle of Man:Manx|IL:Israel:Israeli
IT:Italy:Italian|JM:Jamaica:Jamaican|JP:Japan:Japanese|JE:Jersey:Jersey Island|JO:Jordan:Jordanian
KZ:Kazakhstan:Kazakh|KE:Kenya:Kenyan|KI:Kiribati:I-Kiribati|XK:Kosovo:Kosovar|KW:Kuwait:Kuwaiti
KG:Kyrgyzstan:Kyrgyz|LA:Laos:Lao|LV:Latvia:Latvian|LB:Lebanon:Lebanese|LS:Lesotho:Basotho|LR:Liberia:Liberian
LY:Libya:Libyan|LI:Liechtenstein:Liechtenstein|LT:Lithuania:Lithuanian|LU:Luxembourg:Luxembourgish|MO:Macau:Macanese
MG:Madagascar:Malagasy|MW:Malawi:Malawian|MY:Malaysia:Malaysian|MV:Maldives:Maldivian|ML:Mali:Malian
MT:Malta:Maltese|MH:Marshall Islands:Marshallese|MQ:Martinique:Martinican|MR:Mauritania:Mauritanian
MU:Mauritius:Mauritian|YT:Mayotte:Mahoran|MX:Mexico:Mexican|FM:Micronesia:Micronesian|MD:Moldova:Moldovan
MC:Monaco:Monegasque|MN:Mongolia:Mongolian|ME:Montenegro:Montenegrin|MS:Montserrat:Montserratian|MA:Morocco:Moroccan
MZ:Mozambique:Mozambican|MM:Myanmar:Burmese|NA:Namibia:Namibian|NR:Nauru:Nauruan|NP:Nepal:Nepali
NL:Netherlands:Dutch|NC:New Caledonia:New Caledonian|NZ:New Zealand:New Zealand|NI:Nicaragua:Nicaraguan
NE:Niger:Nigerien|NG:Nigeria:Naija|NU:Niue:Niuean|KP:North Korea:North Korean|MK:North Macedonia:Macedonian
NO:Norway:Norwegian|OM:Oman:Omani|PK:Pakistan:Pakistani|PW:Palau:Palauan|PS:Palestine:Palestinian|PA:Panama:Panamanian
PG:Papua New Guinea:Papua New Guinean|PY:Paraguay:Paraguayan|PE:Peru:Peruvian|PH:Philippines:Filipino|PL:Poland:Polish
PT:Portugal:Portuguese|PR:Puerto Rico:Puerto Rican|QA:Qatar:Qatari|RE:Réunion:Réunion|RO:Romania:Romanian
RU:Russia:Russian|RW:Rwanda:Rwanda|KN:Saint Kitts & Nevis:Kittitian|LC:Saint Lucia:Saint Lucian
VC:Saint Vincent & the Grenadines:Vincentian|WS:Samoa:Samoan|SM:San Marino:Sammarinese
ST:São Tomé & Príncipe:Santomean|SA:Saudi Arabia:Saudi|SN:Senegal:Senegalese|RS:Serbia:Serbian
SC:Seychelles:Seychellois|SL:Sierra Leone:Sierra Leonean|SG:Singapore:Singaporean|SX:Sint Maarten:Sint Maarten
SK:Slovakia:Slovak|SI:Slovenia:Slovenian|SB:Solomon Islands:Solomon Islands|SO:Somalia:Somali
ZA:South Africa:South African|KR:South Korea:Korean|SS:South Sudan:South Sudanese|ES:Spain:Spanish
LK:Sri Lanka:Sri Lankan|SD:Sudan:Sudanese|SR:Suriname:Surinamese|SE:Sweden:Swedish|CH:Switzerland:Swiss
SY:Syria:Syrian|TW:Taiwan:Taiwanese|TJ:Tajikistan:Tajik|TZ:Tanzania:Tanzanian|TH:Thailand:Thai
TL:Timor-Leste:Timorese|TG:Togo:Togolese|TO:Tonga:Tongan|TT:Trinidad & Tobago:Trinidadian|TN:Tunisia:Tunisian
TR:Turkey:Turkish|TM:Turkmenistan:Turkmen|TC:Turks & Caicos Islands:Turks & Caicos|TV:Tuvalu:Tuvaluan|UG:Uganda:Ugandan
UA:Ukraine:Ukrainian|AE:United Arab Emirates:Emirati|GB:United Kingdom:UK|US:United States:US|UY:Uruguay:Uruguayan
VI:US Virgin Islands:Virgin Islands|UZ:Uzbekistan:Uzbek|VU:Vanuatu:Ni-Vanuatu|VA:Vatican City:Vatican
VE:Venezuela:Venezuelan|VN:Vietnam:Vietnamese|WF:Wallis & Futuna:Wallisian|EH:Western Sahara:Sahrawi
YE:Yemen:Yemeni|ZM:Zambia:Zambian|ZW:Zimbabwe:Zimbabwean"""
_ROWS = [r.split(":") for r in _ISO.replace("\n", "|").split("|")]
COUNTRIES: dict[str, str] = {name: word for _, name, word in _ROWS}
ISO: dict[str, str] = {code: name for code, name, _ in _ROWS}
UNKNOWN_COUNTRY = "Unknown Country"

# Other names of a country, and its people.
_COUNTRY_NAMES = {
    "Nigeria": "nigerian", "Rwanda": "rwandan|rwandese", "Ghana": "ghanaian", 
    "Tanzania": "zanzibar|zanzibari", "South Africa": "mzansi|rsa",
    "DR Congo": "drc|dr congo|congo|congo kinshasa|congo-brazzaville|congo brazzaville|republic of the congo|"
                "democratic republic of the congo|democratic republic of congo|zaire",
    "Côte d'Ivoire": "ivory coast|cote divoire|cote d ivoire|cote d'ivoire", "Cape Verde": "cabo verde|cabo-verdean",
    "Eswatini": "swaziland", "United States": "usa|u.s.|u.s.a.|united states of america|american|america",
    "United Kingdom": "u.k.|great britain|britain|british|england|english|scotland|scottish|wales|welsh|"
                      "northern ireland", "Trinidad & Tobago": "trinidad and tobago|trinidad|tobago|trini|trinbago",
    "Antigua & Barbuda": "antigua and barbuda|antigua", "Bosnia & Herzegovina": "bosnia|bosnia and herzegovina",
    "Saint Vincent & the Grenadines": "st vincent|saint vincent|saint vincent and the grenadines",
    "Saint Kitts & Nevis": "st kitts|saint kitts and nevis", "Saint Lucia": "st lucia|st. lucia",
    "São Tomé & Príncipe": "sao tome", "South Korea": "korea|republic of korea|south korean", "Barbados": "bajan",
    "Czechia": "czech republic", "Netherlands": "holland|the netherlands", "Russia": "russian federation",
    "Turkey": "türkiye|turkiye", "Myanmar": "burma", "United Arab Emirates": "uae", "Curaçao": "curacao",
    "Philippines": "the philippines|pinoy", "New Zealand": "aotearoa", "Vietnam": "viet nam", "Gambia": "the gambia",
    "Bahamas": "the bahamas", "Botswana": "motswana", "Réunion": "reunion|reunion island", "Argentina": "argentinian",
    "Zimbabwe": "zim", "Guadeloupe": "gwada", "Dominica": "commonwealth of dominica", "Haiti": "ayiti",
}
# Towns and words in video titles and tags that give a country away.
_HINTS = {
    "Uganda": "kampala|wakaliga|luganda|entebbe|jinja|mbarara|kidandali|galaxy fm ug", "Kenya": "nairobi|mombasa|254|kisumu|sheng",
    "Nigeria": "naija|lagos|abuja|port harcourt|yoruba|igbo|9ja", "Rwanda": "kigali|kinyarwanda|umuziki nyarwanda",
    "Tanzania": "dar es salaam|bongo|bongoflava|wcb wasafi|wasafi|arusha", "DR Congo": "kinshasa|lingala|lubumbashi|brazzaville",
    "South Africa": "johannesburg|durban|soweto|pretoria|cape town|mzansi|kasi", "Ghana": "accra|kumasi|twi",
    "Cameroon": "douala|yaounde", "Côte d'Ivoire": "abidjan", "Senegal": "dakar|wolof", "Angola": "luanda",
    "Cape Verde": "praia", "Mozambique": "maputo", "Ethiopia": "addis ababa|amharic|oromo", "Eritrea": "asmara",
    "Somalia": "mogadishu|hargeisa", "Zambia": "lusaka", "Zimbabwe": "harare|zimdancehall", "Malawi": "lilongwe|blantyre",
    "Burundi": "bujumbura", "Sudan": "khartoum", "South Sudan": "juba", "Morocco": "casablanca|darija",
    "Algeria": "algiers|oran", "Egypt": "cairo", "Jamaica": "kingston jamaica|yard", "Trinidad & Tobago": "port of spain",
    "Haiti": "port-au-prince", "Brazil": "rio de janeiro|sao paulo|são paulo|favela|brasil", "Colombia": "medellin|medellín|bogota",
    "Puerto Rico": "san juan", "Dominican Republic": "santo domingo", "Mexico": "méxico", "France": "paris", "Germany": "berlin",
    "South Korea": "seoul|kpop|k-pop", "Japan": "tokyo|jpop|j-pop", "India": "mumbai|bollywood|punjabi|hindi",
    "United Kingdom": "london|birmingham uk|manchester", "United States": "atlanta|brooklyn|compton|houston",
}
# Too common as other words to mean a country inside a tag.
_AMBIGUOUS = {"georgia", "jordan", "chad", "turkey", "jersey", "guinea", "america", "american", "english", "england",
              "french", "dominica", "niger", "mali", "cuba", "spanish", "us", "uk", "polish", "yard", "indian", "twi",
              "paris", "london", "german", "zim", "kasi", "254", "georgian", "grenada", "malta", "reunion"}

# Styles that keep their own name at home; elsewhere the country goes in front.
NATIVE = {
    "Uganda": "Kidandali|Kadongo Kamu", "Kenya": "Gengetone|Arbantone|Benga|Ohangla",
    "Nigeria": "Fuji / Juju", "Rwanda": "Gakondo Fusion", "Tanzania": "Bongo Flava|Singeli|Taarab",
    "DR Congo": "Soukous|Ndombolo|Lingala|Congolese Rumba", "South Africa": "Amapiano|3-Step|Gqom|Kwaito|Bacardi",
    "Ghana": "Hiplife|Azonto|Asakaa (Ghana Drill)", "Cameroon": "Makossa|Bikutsi", "Côte d'Ivoire": "Coupé-Décalé|Zouglou",
    "Senegal": "Mbalax", "Angola": "Kizomba|Semba|Kuduro|Tarraxinha", "Cape Verde": "Ghetto Zouk|Funaná|Morna",
    "Mozambique": "Marrabenta|Pandza", "Ethiopia": "Ethio-Pop|Tigrinya", "Algeria": "Raï", "Morocco": "Maghreb Pop|Gnawa",
    "Egypt": "Shaabi|Mahraganat", "Zimbabwe": "Zimdancehall|Sungura", "Trinidad & Tobago": "Soca|Power Soca|Groovy Soca|Calypso",
    "Dominica": "Bouyon", "Martinique": "Zouk|Zouk Love", "Haiti": "Kompa", "Puerto Rico": "Reggaeton",
    "Dominican Republic": "Dembow|Bachata|Merengue", "Colombia": "Cumbia|Champeta|Guaracha",
    "Brazil": "Baile Funk|Brazilian Bass|Samba|Sertanejo", "Mexico": "Regional Mexican|Corridos", "Argentina": "RKT",
    "United States": "Chicago House|Miami Bass|Jersey Club|Baltimore Club", "France": "French Touch", "Italy": "Italo Disco",
    "United Kingdom": "UK Garage|UK Drill|Grime|UK Funky|Speed Garage|Bassline", "South Korea": "K-Pop", "Japan": "J-Pop|City Pop",
    "India": "Bollywood|Bhangra", "Ukraine": "", "Romania": "Manele", "Greece": "Laïko",
}
_HOME = {g: c for c, gs in NATIVE.items() for g in gs.split("|") if g}

# What each country's crates offer from the start. Settings can change all of it.
_TREE = {
    "Uganda": "Ugandan Reggae|Ugandan Dancehall|Kidandali|Ugandan Afrobeat|Kadongo Kamu|Ugandan Hip-Hop|Ugandan R&B|Ugandan Gospel",
    "Kenya": "Kenyan Pop|Gengetone|Arbantone|Benga|Kenyan Afrofusion|Kenyan Hip-Hop|Ohangla",
    "Nigeria": "Naija Afrobeat|Naija Afrosoul|Naija Alte|Naija Street-Pop|Naija Afro-Fusion|Naija Hip-Hop|Fuji / Juju|Naija Highlife",
    "Rwanda": "Rwanda Afrobeats|Rwanda Afrosoul|Rwanda Pop|Gakondo Fusion|Rwanda Hip-Hop",
    "Tanzania": "Bongo Flava|Singeli|Taarab", "DR Congo": "Soukous|Ndombolo|Lingala|Congolese Rumba",
    "South Africa": "Amapiano|South African Afro House|3-Step|Gqom|Kwaito|South African Hip-Hop|Bacardi",
    "Ghana": "Ghana Afrobeats|Hiplife|Ghana Highlife|Asakaa (Ghana Drill)|Azonto", "Cameroon": "Makossa|Bikutsi",
    "Côte d'Ivoire": "Coupé-Décalé|Zouglou", "Senegal": "Mbalax", "Angola": "Kizomba|Semba|Kuduro|Tarraxinha|Angolan Afro-Tech",
    "Cape Verde": "Ghetto Zouk|Cape Verdean Zouk Love|Funaná", "Mozambique": "Marrabenta|Mozambican Afro-Tech",
    "Ethiopia": "Ethio-Pop|Tigrinya", "Somalia": "Somali Pop", "Algeria": "Raï", "Morocco": "Maghreb Pop",
    "Egypt": "Shaabi|Mahraganat",
    "Jamaica": "Jamaican Dancehall|Jamaican Roots Reggae|Jamaican Reggae|Jamaican Lovers Rock|Jamaican Dub|Jamaican Ska",
    "Trinidad & Tobago": "Soca|Power Soca|Groovy Soca|Calypso", "Dominica": "Bouyon", "Martinique": "Zouk|Zouk Love", "Haiti": "Kompa",
    "Puerto Rico": "Reggaeton|Puerto Rican Salsa", "Dominican Republic": "Dembow|Bachata|Merengue",
    "Colombia": "Cumbia|Colombian Reggaeton|Colombian Salsa", "Cuba": "Cuban Salsa", "Brazil": "Baile Funk",
    "United States": "US Hip-Hop|US Trap|US R&B|US Soul|US Pop|US House|Chicago House|US Deep House|US Tech House|"
                     "US Afro-Latin House|Miami Bass|Jersey Club",
    "United Kingdom": "UK Garage|UK Drill|Grime|UK Funky|UK Drum & Bass|UK Jungle|UK Afrobeats",
    "Germany": "German Melodic Techno|German Techno|German Eurodance", "Netherlands": "Dutch EDM / Big Room",
    "France": "French Touch|French House|French Nu-Disco", "Italy": "Italo Disco",
}
DEFAULT_GENRE_TREE = {c: g.split("|") for c, g in _TREE.items()}
REGIONS = {
    "East Africa": "Uganda|Kenya|Rwanda|Tanzania|Ethiopia|Somalia|Burundi|Eritrea|Djibouti|South Sudan|Sudan|Madagascar|Mauritius|"
                   "Seychelles|Comoros|Réunion|Mayotte",
    "West Africa": "Nigeria|Ghana|Côte d'Ivoire|Senegal|Mali|Guinea|Guinea-Bissau|Benin|Togo|Burkina Faso|Niger|Gambia|Liberia|"
                   "Sierra Leone|Mauritania|Cape Verde",
    "Central & Southern Africa": "DR Congo|Cameroon|South Africa|Angola|Mozambique|Zambia|Zimbabwe|Malawi|Botswana|Namibia|Lesotho|"
                                 "Eswatini|Gabon|Chad|Central African Republic|Equatorial Guinea|São Tomé & Príncipe",
    "North Africa & Middle East": "Algeria|Morocco|Egypt|Tunisia|Libya|Western Sahara|Israel|Palestine|Lebanon|Syria|Jordan|Iraq|Iran|"
                                  "Saudi Arabia|Yemen|Oman|Qatar|Bahrain|Kuwait|United Arab Emirates|Turkey",
    "Caribbean": "Jamaica|Trinidad & Tobago|Dominica|Martinique|Guadeloupe|Haiti|Barbados|Saint Lucia|Grenada|Antigua & Barbuda|"
                 "Bahamas|Saint Vincent & the Grenadines|Saint Kitts & Nevis|Curaçao|Aruba|Bermuda|Cayman Islands|Montserrat|"
                 "US Virgin Islands|British Virgin Islands|Anguilla|Sint Maarten|Turks & Caicos Islands",
    "Latin America": "Puerto Rico|Dominican Republic|Colombia|Cuba|Brazil|Mexico|Argentina|Chile|Peru|Venezuela|Ecuador|Bolivia|"
                     "Paraguay|Uruguay|Panama|Costa Rica|Guatemala|Honduras|El Salvador|Nicaragua|Belize|Guyana|Suriname|French Guiana",
    "North America": "United States|Canada|Greenland",
}
_ASIA = set("""Afghanistan|Bangladesh|Bhutan|Brunei|Cambodia|China|Hong Kong|India|Indonesia|Japan|Kazakhstan|Kyrgyzstan|Laos|Macau
Malaysia|Maldives|Mongolia|Myanmar|Nepal|North Korea|Pakistan|Philippines|Singapore|South Korea|Sri Lanka|Taiwan|Tajikistan|Thailand
Timor-Leste|Turkmenistan|Uzbekistan|Vietnam""".replace("\n", "|").split("|"))
_OCEANIA = set("""American Samoa|Australia|Cook Islands|Fiji|French Polynesia|Guam|Kiribati|Marshall Islands|Micronesia|Nauru
New Caledonia|New Zealand|Niue|Palau|Papua New Guinea|Samoa|Solomon Islands|Tonga|Tuvalu|Vanuatu|Wallis & Futuna""".replace("\n", "|").split("|"))

# Kinds of music any country can have (besides the genre list in Settings).
BASE_GENRES = ["Pop", "Afrosoul", "Afro-Fusion", "Afro-Tech", "Afroswing", "Alte", "Street-Pop", "Highlife", "Gospel", "Soul", "Funk",
               "Rock", "Jazz", "Blues", "Folk", "Metal", "Punk", "Indie", "Trap", "Drill", "Roots Reggae", "Lovers Rock", "Dub", "Ska",
               "Salsa", "Latin House", "Afro-Latin House", "Jungle", "Melodic Techno", "Melodic House", "Organic House",
               "EDM / Big Room", "Indie Dance", "Eurodance", "Garage", "Slap House", "Electro House", "Rumba"]
_BASE_ALIASES = {
    "hip hop": "Hip-Hop", "hiphop": "Hip-Hop", "rap": "Hip-Hop", "hip hop/rap": "Hip-Hop", "afro soul": "Afrosoul",
    "afro r&b": "Afrosoul", "afro rnb": "Afrosoul", "afrofusion": "Afro-Fusion", "afro fusion": "Afro-Fusion",
    "alté": "Alte", "alternative": "Indie", "afro tech": "Afro-Tech", "afrotech": "Afro-Tech", "street pop": "Street-Pop",
    "big room": "EDM / Big Room", "edm": "EDM / Big Room", "euro dance": "Eurodance", "nu disco": "Nu-Disco",
    "drum n bass": "Drum & Bass", "dnb": "Drum & Bass", "rnb": "R&B", "rhythm and blues": "R&B",
    "rhythm & blues": "R&B", "contemporary r&b": "R&B", "neo soul": "Soul", "gospel music": "Gospel", "afro swing": "Afroswing",
    "roots": "Roots Reggae", "conscious reggae": "Roots Reggae", "ragga": "Dancehall", "dance hall": "Dancehall",
    # Styles with a home
    "genge": "Gengetone", "genge tone": "Gengetone", "arbantone": "Arbantone", "rhumba": "Congolese Rumba",
    "lingala music": "Lingala", "sebene": "Soukous", "seben": "Soukous", "bongo flavour": "Bongo Flava", "bongoflava": "Bongo Flava",
    "bongo fleva": "Bongo Flava", "3 step": "3-Step", "3step": "3-Step", "three step": "3-Step", "private school": "Amapiano",
    "piano log drum": "Amapiano", "yanos": "Amapiano", "barcadi": "Bacardi", "asakaa": "Asakaa (Ghana Drill)",
    "ghana drill": "Asakaa (Ghana Drill)", "highlife": "Highlife", "coupe decale": "Coupé-Décalé", "coupé décalé": "Coupé-Décalé",
    "rai": "Raï", "chaabi": "Shaabi", "mahraganat": "Mahraganat", "fuji": "Fuji / Juju", "juju": "Fuji / Juju", "konpa": "Kompa",
    "compas": "Kompa", "funk carioca": "Baile Funk", "brazilian funk": "Baile Funk", "funk mandelao": "Baile Funk", "mandelao": "Baile Funk",
    "perreo": "Reggaeton", "neo perreo": "Reggaeton", "urbano latino": "Reggaeton", "ukg": "UK Garage", "2 step": "UK Garage",
    "kpop": "K-Pop", "k pop": "K-Pop", "jpop": "J-Pop", "j pop": "J-Pop", "french house": "French House", "kadongokamu": "Kadongo Kamu",
    "band music uganda": "Kidandali", "ethiopian pop": "Ethio-Pop", "trinibad": "Trinidadian Dancehall", "gakondo": "Gakondo Fusion",
    "zim dancehall": "Zimdancehall", "corridos tumbados": "Corridos", "banda": "Regional Mexican", "makossa": "Makossa",
}
# Whole names people write (Settings adds more).
DEFAULT_ALIASES = {
    "ug reggae": "Ugandan Reggae", "ug dancehall": "Ugandan Dancehall", "naija r&b": "Naija Afrosoul", "naija rnb": "Naija Afrosoul",
    "naija": "Naija Afrobeat", "rwanda afro": "Rwanda Afrobeats", "genge": "Gengetone", "rhumba": "Congolese Rumba", "dnb": "Drum & Bass",
    "highlife (ghana)": "Ghana Highlife", "highlife (nigeria)": "Naija Highlife", "afro pop kenya": "Kenyan Pop",
}
# Families for the big crates across countries ("All Reggae & Dancehall").
FAMILIES = (
    ("Reggae & Dancehall", r"reggae|dancehall|lovers rock|\bdub\b|\bska\b"), ("Amapiano, Gqom & 3-Step", r"amapiano|gqom|3-step|bacardi|kwaito"),
    ("Afrobeats & Afro-Fusion", r"afrobeats?|afro-?fusion|afrosoul|alte|street-pop|afroswing|bongo flava|kidandali|azonto|highlife|hiplife"),
    ("Hip-Hop, Trap & Drill", r"hip-?\s?hop|trap|drill|grime|gengetone|arbantone|asakaa"), ("R&B & Soul", r"r&b|soul"),
    ("Congolese & Rumba", r"soukous|ndombolo|lingala|rumba|coup"), ("Zouk & Kizomba", r"zouk|kizomba|semba|tarraxinha|kompa"),
    ("Soca & Carnival", r"soca|calypso|bouyon"), ("Latin", r"reggaeton|dembow|bachata|salsa|merengue|cumbia|baile|guaracha"),
    ("House", r"house|afro-tech"), ("Techno & Trance", r"techno|trance"), ("Bass Music", r"drum & bass|jungle|garage|dubstep|bass|breaks"),
    ("Pop", r"\bpop\b|-pop"),
)

# Artists DJs meet most, so the country is known at once and without a search.
_ARTISTS = {
    "UG": "bobi wine|jose chameleone|chameleone|bebe cool|sheebah|sheebah karungi|eddy kenzo|azawi|fik fameica|spice diana|john blaq|"
          "vinka|winnie nwagi|irene ntale|lydia jazmine|rema namakula|david lutalo|pallaso|weasel|radio and weasel|navio|gnl zamba|"
          "maurice kirya|juliana kanyomozi|iryn namubiru|king saha|ykee benda|joshua baraka|elijah kitaka|vyroota|madrat and chiko|"
          "an-known prosper|alien skin|gravity omutujju|geosteady|levixone|big eye|apass|daddy andre|nina roz|cindy sanyu|karole kasita|"
          "liam voice|jowy landa|ava peace|grenade official|chosen becky|pia pounds|kenneth mugabi|afrigo band|paul kafeero|b2c",
    "KE": "sauti sol|nyashinski|otile brown|khaligraph jones|ethic|ochungulo family|sailors|bien|nviiri the storyteller|bensoul|"
          "nameless|wahu|jua cali|nonini|e-sir|akothee|willy paul|bahati|karun|blinky bill|muthoni drummer queen|size 8|octopizzo|"
          "trio mio|matata|savara|h_art the band|nikita kering|mejja|femi one|wakadinali|prince indah|suzanna owiyo|ayub ogada|"
          "sofiya nzau|coster ojwang|tipsy gee|maandy|breeder lw|buruklyn boyz|iyanii|charisma|okello max",
    "NG": "burna boy|wizkid|davido|tiwa savage|rema|ayra starr|asake|tems|omah lay|fireboy dml|olamide|ckay|joeboy|tekno|mr eazi|"
          "yemi alade|kizz daniel|patoranking|2baba|2face idibia|d'banj|p-square|psquare|flavour|phyno|falz|simi|adekunle gold|"
          "ruger|bnxn|buju|oxlade|victony|lojay|zlatan|naira marley|mayorkun|peruzzi|fela kuti|femi kuti|seun kuti|tony allen|"
          "king sunny ade|ebenezer obey|k1 de ultimate|cruel santino|odunsi|lady donli|tay iwar|seyi vibez|shallipopi|odumodublvck|"
          "young jonn|bella shmurda|portable|blaqbonez|ladipoe|johnny drille|chike|waje|asa|brymo|niniola|teni|wande coal|spinall|"
          "kunle afolayan|duncan mighty|timaya|harrysong|skales|korede bello|di'ja|reekado banks|runtown|iyanya|sean tizzle|qing madi|kcee",
    "RW": "bruce melodie|the ben|meddy|king james|butera knowless|riderman|tom close|juno kizigenza|ariel wayz|kenny sol|"
          "bwiza|chriss eazy|christopher muneza|alyn sano|marina|israel mbonyi|mani martin|platini|element eleeeh|knowless|danny nanone|okkama",
    "TZ": "diamond platnumz|harmonize|rayvanny|zuchu|ali kiba|alikiba|nandy|mbosso|lava lava|vanessa mdee|jux|marioo|jay melody|"
          "darassa|professor jay|lady jaydee|aslay|ben pol|navy kenzo|maua sama|barnaba|dulla makabila|abigail chams|saida karoli",
    "CD": "fally ipupa|koffi olomide|innoss'b|innossb|ferre gola|werrason|papa wemba|awilo longomba|franco|tabu ley rochereau|"
          "kanda bongo man|jb mpiana|pepe kalle|mbilia bel|madilu system|wenge musica|extra musica|fabregas|gaz mawete|"
          "heritier watanabe|robinio mundibu|tshala muana|zaiko langa langa|ya levis",
    "ZA": "kabza de small|dj maphorisa|master kg|nomcebo zikode|black coffee|dbn gogo|focalistic|young stunna|uncle waffles|tyla|"
          "makhadzi|sho madjozi|cassper nyovest|nasty c|aka|kwesta|emtee|zakes bantwini|sun-el musician|shimza|themba|culoe de song|"
          "babes wodumo|distruction boyz|dj lag|dj tira|mafikizolo|brenda fassie|mandoza|dj zinhle|kelvin momo|de mthuda|"
          "musa keys|tyler icu|dj stokie|mfr souls|vigro deep|major league djz|daliwonga|boohle|sir trill|ami faku|msaki|simmy|"
          "heavy-k|thakzin|morda|dlala thukzin|oscar mbo|caiiro|enoo napa|da capo|mi casa|lira|a-reece|shekhinah|elaine|bongo maffin|"
          "trompies|oskido|goldfish|die antwoord|miriam makeba|hugh masekela|lucky dube|ladysmith black mambazo|nkosazana daughter|"
          "lady du|reece madlisa|busta 929|mr jazziq|kamo mphela|njelic|pabi cooper|ch'cco|aymos|scotts maphuma|leemckrazy|ciza",
    "GH": "sarkodie|shatta wale|stonebwoy|black sherif|king promise|kidi|kuami eugene|gyakie|amaarae|r2bees|fuse odg|efya|"
          "kwesi arthur|medikal|yaw tog|camidoh|joey b|m.anifest|becca|bisa kdei|e.l|castro|reggie rockstone|obrafour|daddy lumba|"
          "amakye dede|moliy|lasmid|olivetheboy|mr drew|wendy shay|samini|ofori amponsah|kojo antwi|kweku flick|jay bahd|o'kenneth",
    "CM": "manu dibango|charlotte dipanda|locko|stanley enow|tenor|mr leo|daphne|petit pays|lady ponce|richard bona|les tetes brulees",
    "CI": "dj arafat|magic system|serge beynaud|alpha blondy|tiken jah fakoly|debordo leekunfa|meiway|didi b|suspect 95|himra|josey|roseline layo",
    "SN": "youssou n'dour|baaba maal|viviane chidid|wally seck|waly seck|ismael lo|positive black soul|orchestra baobab",
    "ML": "salif keita|amadou & mariam|amadou and mariam|ali farka toure|oumou sangare|toumani diabate|fatoumata diawara|",
    "AO": "anselmo ralph|c4 pedro|bonga|os detroia|matias damasio|yola semedo|yuri da cunha|titica|dj malvado|",
    "CV": "cesaria evora|nelson freitas|mayra andrade|suzanna lubrano|djodje|elji beatzkilla|tito paris",
    "MZ": "lizha james|mr bow|neyma|ziqo|djy tarico|preck|nelson tivane",
    "ET": "teddy afro|aster aweke|mulatu astatke|mahmoud ahmed|rophnan|betty g|hachalu hundessa|gigi|jano band",
    "ZM": "yo maps|macky 2|slapdee|mampi|cleo ice queen|bobby east|b flow|chef 187|jemax",
    "ZW": "winky d|jah prayzah|oliver mtukudzi|thomas mapfumo|holy ten|ammara brown|takura|killer t|enzo ishall|freeman hkd|soul jah love",
    "MW": "tay grin|patience namadingo|driemo|eli njuchi|lucius banda|wambali mkandawire",
    "BI": "sat-b|sat b|kidum|big fizzo|jean pierre nimbona", "NA": "gazza|the dogg|king tee dee|lioness", "BW": "vee mampeezy|charma gal|han c",
    "DZ": "khaled|cheb khaled|cheb mami|rachid taha|soolking|djalil palermo|warda", "MA": "saad lamjarred|douzi|elgrandetoto|hatim ammor|manal",
    "EG": "amr diab|mohamed ramadan|hassan shakosh|wegz|mohamed mounir|sherine|omar kamal|marwan pablo|tamer hosny", "TN": "balti|samara|emel",
    "JM": "bob marley|bob marley & the wailers|damian marley|ziggy marley|stephen marley|skip marley|vybz kartel|popcaan|mavado|sean paul|shaggy|beenie man|bounty killer|"
          "buju banton|sizzla|capleton|chronixx|protoje|koffee|spice|shenseea|konshens|busy signal|demarco|charly black|gyptian|"
          "beres hammond|gregory isaacs|dennis brown|jimmy cliff|toots & the maytals|toots and the maytals|burning spear|peter tosh|"
          "freddie mcgregor|barrington levy|yellowman|super cat|shabba ranks|elephant man|aidonia|alkaline|masicka|skillibeng|"
          "valiant|teejay|dexta daps|jah cure|tarrus riley|romain virgo|richie spice|luciano|anthony b|lee scratch perry|king tubby|"
          "cocoa tea|sanchez|garnett silk|wayne wonder|mr. vegas|mr vegas|ding dong|christopher martin|lila ike|jesse royal|kranium|"
          "inner circle|chaka demus & pliers|sister nancy|i-octane|tanya stephens|lady saw|diana king|govana|tommy lee sparta",
    "TT": "machel montano|bunji garlin|fay-ann lyons|destra|destra garcia|kes|voice|patrice roberts|nailah blackman|calypso rose|"
          "mighty sparrow|kerwin du bois|farmer nappy|nadia batson|trinidad killa|prince swanny|david rudder|mical teja|yung bredda",
    "BB": "rihanna|alison hinds|edwin yearwood|rupee|krosfyah|lil rick|marzville|peter ram|leadpipe", "DM": "triple kay|wck|asa bantan",
    "GD": "mr. killa|mr killa|lavaman|tallpree", "VC": "skinny fabulous|kevin lyttle|problem child", "HT": "carimi|t-vice|sweet micky|klass|"
          "harmonik|nu look|tabou combo|michael brun|djakout", "MQ": "kassav|kassav'|kalash|jocelyne beroard|princess lover",
    "GP": "admiral t|keros-n|perle lama|tanya saint-val",
    "PR": "daddy yankee|don omar|wisin|wisin & yandel|yandel|bad bunny|ozuna|anuel aa|rauw alejandro|tego calderon|ivy queen|nicky jam|"
          "zion & lennox|hector lavoe|el gran combo|gilberto santa rosa|marc anthony|luis fonsi|ricky martin|myke towers|jhayco|farruko|arcangel",
    "DO": "romeo santos|aventura|juan luis guerra|el alfa|rochy rd|tokischa|chimbala|el cata|elvis crespo|fulanito|kiko el crazy|toño rosario|anthony santos|prince royce",
    "CO": "shakira|j balvin|maluma|karol g|feid|carlos vives|joe arroyo|grupo niche|bomba estereo|manuel turizo|sebastian yatra|blessd|ryan castro|systema solar",
    "CU": "celia cruz|buena vista social club|gente de zona|compay segundo|los van van|cimafunk|osmani garcia|jacob forever",
    "BR": "anitta|ludmilla|mc kevinho|mc fioti|pabllo vittar|alok|vintage culture|dennis dj|mc carol|jorge ben jor|gilberto gil|caetano veloso|"
          "tim maia|sergio mendes|seu jorge|cat dealers|dubdogz|mochakk|pedro sampaio|mc livinho|mc hariel|marcos valle",
    "MX": "peso pluma|luis miguel|cafe tacvba|natanael cano|junior h|vicente fernandez|belinda",
    "AR": "bizarrap|duki|tini|nicki nicole|maria becerra|l-gante|khea|hernan cattaneo|soda stereo|emilia", "PA": "sech|el general|boza|rubén blades|ruben blades",
    "CL": "ricardo villalobos|cris mj|polima westcoast|matias aguayo", "VE": "oscar d'leon|danny ocean|arca|chino y nacho",
    "US": "kendrick lamar|jay-z|jay z|nas|eminem|kanye west|travis scott|future|migos|cardi b|lil wayne|50 cent|dr. dre|snoop dogg|2pac|"
          "the notorious b.i.g.|notorious b.i.g.|usher|beyonce|beyoncé|chris brown|r. kelly|mary j. blige|sza|alicia keys|john legend|ne-yo|"
          "michael jackson|prince|stevie wonder|marvin gaye|whitney houston|aretha franklin|james brown|bruno mars|taylor swift|"
          "ariana grande|lady gaga|justin timberlake|katy perry|billie eilish|frankie knuckles|masters at work|louie vega|kerri chandler|"
          "marshall jefferson|larry heard|mr. fingers|moodymann|theo parrish|kerri|dj sneak|green velvet|claude vonstroke|honey dijon|"
          "derrick carter|roger sanchez|armand van helden|todd terry|todd edwards|osunlade|skrillex|diplo|major lazer|"
          "marshmello|the chainsmokers|missy elliott|timbaland|ciara|aaliyah|tlc|destiny's child|outkast|ludacris|t.i.|lil jon|"
          "2 live crew|uncle luke|dj khaled|rick ross|nicki minaj|megan thee stallion|doja cat|lil baby|gunna|post malone|"
          "playboi carti|metro boomin|earth, wind & fire|earth wind & fire|chic|kool & the gang|donna summer|gloria gaynor|"
          "juan atkins|derrick may|jeff mills|carl craig|robert hood|dj funk|uniiqu3|dj jayhood|dj sliink|gordo|john summit",
    "GB": "stormzy|skepta|dave|central cee|j hus|headie one|digga d|wiley|kano|dizzee rascal|jme|giggs|not3s|kojo funds|"
          "adele|ed sheeran|dua lipa|calvin harris|disclosure|jorja smith|ella mai|craig david|artful dodger|so solid crew|"
          "ms. dynamite|ms dynamite|shy fx|chase & status|sub focus|andy c|roni size|goldie|ltj bukem|high contrast|wilkinson|"
          "rudimental|the prodigy|the chemical brothers|chemical brothers|fatboy slim|basement jaxx|carl cox|sasha|john digweed|jamie jones|"
          "patrick topping|hot since 82|michael bibi|camelphat|duke dumont|gorgon city|joy orbison|burial|skream|four tet|"
          "bicep|floating points|jamie xx|fred again..|fred again|pinkpantheress|raye|mist|aj tracey|unknown t|russ millions|tion wayne|steel pulse|ub40|"
          "aswad|maxi priest|soul ii soul|sade|amy winehouse|elton john|queen|the beatles|david bowie|pet shop boys|new order|depeche mode|jungle|kasabian|coldplay|kurupt fm|mungo's hi fi|nia archives|cloonee|chris lake|riton|joel corry|sam smith|jax jones|sigala|s-x|nsg|maleek berry|afro b",
    "IE": "u2|sinead o'connor|kojaque|rejjie snow|krystal klear|mano le tough|annie mac|kettama|rebuke", "CA": "drake|the weeknd|justin bieber|kaytranada|partynextdoor|tory lanez|"
          "deadmau5|richie hawtin|art department|jacques greene|nelly furtado|kardinal offishall|snow|daniel caesar|rezz",
    "AU": "fisher|dom dolla|tame impala|kylie minogue|flume|sia|the kid laroi|peking duk|pnau|what so not|hayden james|rufus du sol|rüfüs du sol|mall grab|"
          "dj boring|sonny fodera|", "NZ": "lorde|fat freddy's drop|katchafire|chaos in the cbd|the upbeats|sola rosa",
    "FR": "daft punk|david guetta|justice|cassius|bob sinclar|martin solveig|dj snake|aya nakamura|gims|maître gims|maitre gims|dadju|"
          "laurent garnier|st germain|kungs|petit biscuit|modjo|stardust|alan braxe|breakbot|folamour|booba|jul|niska|"
          "tayc|hatik|pnl|mc solaar|ofenbach|agoria|kavinsky|m83|air|madeon|gesaffelstein|dimitri from paris",
    "BE": "stromae|lost frequencies|charlotte de witte|amelie lens|technotronic|netsky|dimitri vegas & like mike|damso|2 many djs|soulwax|front 242",
    "NL": "tiësto|tiesto|armin van buuren|martin garrix|hardwell|afrojack|nicky romero|fedde le grand|oliver heldens|don diablo|"
          "ferry corsten|joris voorn|michel de hey|2 unlimited|vengaboys|san holo|reinier zonneveld|sefa|angerfist|chocolate puma|broederliefde|frenna|ronnie flex|noisia|chef'special",
    "DE": "paul kalkbrenner|robin schulz|zedd|purple disco machine|dixon|âme|ame|solomun|boris brejcha|paul van dyk|atb|scooter|"
          "sven väth|sven vath|kraftwerk|snap!|snap|haddaway|real mccoy|loco dice|chris liebing|ben klock|marcel dettmann|claptone|felix jaehn|alle farben|seeed|gentleman|tujamo|monolink|fritz kalkbrenner|culture beat|milky chance|modeselektor|moderat|helene fischer|apache 207|capital bra",
    "IT": "benny benassi|gigi d'agostino|eiffel 65|joseph capriati|marco carola|tale of us|giorgio moroder|anyma|deborah de luca|"
          "meduza|maneskin|måneskin|robert miles|black box|49ers|corona|ilario alicante|sfera ebbasta|mind against|agents of time|fideles",
    "ES": "rosalia|rosalía|enrique iglesias|quevedo|c. tangana|paco osuna|wade|cuartero|rels b|ana mena", "PT": "buraka som sistema|branko|dj marfox|"
          "richie campbell|dino d'santiago|dj nigga fox|pete tha zouk|diego miranda|mishlawi", "SE": "avicii|swedish house mafia|axwell|"
          "eric prydz|sebastian ingrosso|steve angello|abba|robyn|adam beyer|zara larsson|galantis|alesso|ace of base|roxette|basshunter|otto knows",
    "NO": "kygo|röyksopp|royksopp|todd terje|lindstrøm|alan walker|lindstrom|prins thomas|matoma|cashmere cat|a-ha", "DK": "kölsch|kolsch|trentemøller|martin jensen|lukas graham|aqua|mø|hedegaard",
    "FI": "darude|bomfunk mc's|the rasmus|yotto", "IS": "björk|bjork|ólafur arnalds|gusgus|kiasmos|daði freyr", "CH": "dj antoine|remady|yello|adriatique",
    "AT": "kruder & dorfmeister|parov stelar|falco|camo & krooked|klangkarussell", "PL": "catz 'n dogz|c-bool|vtss|margaret|taco hemingway",
    "RO": "inna|alexandra stan|akcent|edward maya|raresh|rhadoo|petre inspirescu|minelli", "MD": "o-zone|dan balan|carla's dreams",
    "RU": "nina kraviz|little big|t.a.t.u.|tatu|proxy|arty|zivert|miyagi & andy panda", "UA": "artbat|miss monique|go_a|okean elzy|korolova|verka serduchka",
    "GR": "vangelis|argy|nana mouskouri|anna vissi|snik|konstantinos argiros", "TR": "tarkan|mahmut orhan|sezen aksu|burak yeter|ilkay sencan|ummet ozcan|hadise|ezhel",
    "RS": "ceca|tijana t|marko nastic", "IL": "infected mushroom|guy gerber|vini vici|omer adam|static & ben el|red axes|guy j|astrix|ace ventura",
    "LB": "nancy ajram|fairuz|elissa|mashrou' leila", "IR": "googoosh|arash|sevdaliza|", "KR": "bts|blackpink|psy|bigbang|peggy gou|newjeans|stray kids|twice|exo|seventeen|le sserafim|aespa",
    "JP": "nujabes|yellow magic orchestra|ryuichi sakamoto|ken ishii|satoshi tomiie|soichi terada|perfume|yoasobi|kyary pamyu pamyu|mariya takeuchi|tatsuro yamashita|towa tei",
    "IN": "a.r. rahman|a. r. rahman|ar rahman|arijit singh|diljit dosanjh|badshah|yo yo honey singh|sidhu moose wala|ap dhillon|karan aujla|shreya ghoshal|nucleya|guru randhawa|neha kakkar|divine|b praak",
    "PK": "atif aslam|nusrat fateh ali khan|hasan raheem|ali sethi|", "PH": "sb19|sarah geronimo|manila grey|ez mil|bini", "ID": "rich brian|weird genius|dipha barus|siti badriah|via vallen|niki",
    "CN": "jackson wang|lay zhang|higher brothers", "TW": "jay chou|a-mei|jolin tsai", "TH": "milli|lisa manobal|f.hero", "VN": "son tung m-tp|hoaprox|hoang thuy linh", "MY": "yuna|siti nurhaliza",
    "SG": "jj lin|gentle bones", "FJ": "savuto|rosiloa",
}


def _plain(s: str) -> str:
    s = "".join(c for c in unicodedata.normalize("NFKD", str(s)) if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s.replace("’", "'").lower()).strip()


ARTIST_COUNTRY = {_plain(a): ISO[c] for c, names in _ARTISTS.items() for a in names.split("|") if a}

_NAME_OF: dict[str, str] = {}
for _c, _w in reversed(COUNTRIES.items()):
    for _n in (_w, _c, _c.replace("&", "and")):
        _NAME_OF[_plain(_n)] = _c
for _c, _n in _COUNTRY_NAMES.items():
    for _x in _n.split("|"):
        _NAME_OF[_plain(_x)] = _c
_NAME_OF.update({"samoan": "Samoa", "virgin islands": "US Virgin Islands", "ivory coast": "Côte d'Ivoire"})
_PREFIX = re.compile(r"^(" + "|".join(re.escape(n) for n in sorted(_NAME_OF, key=len, reverse=True)) + r")\b[\s\-]*", re.I)


def _key(genre: str) -> str:
    """"Hip Hop", "Hip-Hop" and "hiphop" are one genre; so are Afrobeat and Afrobeats."""
    g = re.sub(r"[^\w&+()]+", "", _plain(genre).replace(" and ", "&"))
    return re.sub(r"s$", "", g) if len(g) > 5 else g


# ── settings ────────────────────────────────────────────────────────────────

# What tells a genre: words in titles and YouTube tags, and artists who stand for it. The
# rules that fit a song are given to Gemini with it. "genre:country:words:artists".
_RULES = """House::house music|classic house|vocal house:frankie knuckles|masters at work|kerri chandler|mk
Deep House::deep house|organic deep:larry heard|black loops|moodymann|jimpster
Tech House::tech house|minimal tech house:fisher|chris lake|john summit|dom dolla|mau p|michael bibi
Afro House::afro house|3 step|ancestral|afro deep:black coffee|themba|shimza|culoe de song|caiiro|enoo napa|keinemusik
Progressive House::progressive house|melodic progressive:eric prydz|sasha|john digweed|hernan cattaneo|guy j
Techno::techno|peak time|warehouse techno:adam beyer|charlotte de witte|amelie lens|jeff mills|ben klock
Trance::trance|uplifting trance:armin van buuren|above and beyond|paul van dyk|ferry corsten
Drum & Bass::drum and bass|dnb|jungle|liquid|neurofunk:andy c|sub focus|chase and status|wilkinson|noisia|calibre
UK Garage:United Kingdom:uk garage|ukg|2 step|speed garage:mj cole|artful dodger|todd edwards|interplanetary criminal|sammy virji
Dubstep::dubstep|riddim dubstep|brostep:skream|benga|mala|skrillex|excision
Amapiano:South Africa:amapiano|yanos|log drum|private school piano|sgija:kabza de small|dj maphorisa|kelvin momo|uncle waffles|tyler icu
Gqom:South Africa:gqom|gqom tech|taxi kick:dj lag|babes wodumo|distruction boyz|dlala thukzin
Kidandali:Uganda:kidandali|band music|afro kidandali:radio and weasel|jose chameleone|david lutalo|king saha|rema namakula|geosteady
Ugandan Dancehall:Uganda:ugandan dancehall|luga flow dancehall|kampala dancehall:bebe cool|sheebah|vinka|pallaso|alien skin|ziza bafana|cindy sanyu
Kadongo Kamu:Uganda:kadongo kamu|kadongokamu:paul kafeero|herman basudde|fred sebatta|mathias walukagga
Gengetone:Kenya:gengetone|genge|sheng rap:ethic|sailors|ochungulo family|mejja|wakadinali
Arbantone:Kenya:arbantone|arbantoni:tipsy gee|gody tennor|lil maina
Bongo Flava:Tanzania:bongo flava|bongo fleva|bongo:diamond platnumz|harmonize|rayvanny|zuchu|ali kiba|nandy|mbosso
Singeli:Tanzania:singeli|sisso|mchiriku:dulla makabila|msaga sumu|meja kunta|jay mitta
Rwanda Afrobeats:Rwanda:rwandan afrobeats|kinyarwanda|nyarwanda:bruce melodie|kenny sol|juno kizigenza|ariel wayz|chriss eazy
Naija Afrobeat:Nigeria:naija afrobeats|naija|afrobeats|afropop:burna boy|wizkid|davido|asake|rema|ayra starr|omah lay
Naija Street-Pop:Nigeria:street pop|street hop|zanku|mara:zlatan|naira marley|seyi vibez|shallipopi|portable
Ghana Highlife:Ghana:highlife|hiplife|palmwine:daddy lumba|kojo antwi|amakye dede|kuami eugene
Asakaa (Ghana Drill):Ghana:asakaa|kumerica|ghana drill:yaw tog|black sherif|jay bahd|kwaku dmc
Coupé-Décalé:Côte d'Ivoire:coupe decale|afro ivoire|rap ivoire:dj arafat|serge beynaud|magic system|debordo leekunfa
Soukous:DR Congo:soukous|sebene|seben|kwassa kwassa:kanda bongo man|awilo longomba|pepe kalle|extra musica|diblo dibala
Ndombolo:DR Congo:ndombolo|atalaku|mabanga:koffi olomide|werrason|jb mpiana|fally ipupa|ferre gola|fabregas
Lingala:DR Congo:lingala|lingala music|congo kinshasa:innoss'b|gaz mawete|robinio mundibu|heritier watanabe
Congolese Rumba:DR Congo:congolese rumba|rumba congolaise|rhumba:franco|tabu ley rochereau|papa wemba|madilu system|mbilia bel
Kuduro:Angola:kuduro|batida:buraka som sistema|dj znobia|os lambas|titica
Kizomba:Angola:kizomba|semba|tarraxinha:anselmo ralph|c4 pedro|matias damasio|yola semedo
Mbalax:Senegal:mbalax|sabar:youssou n'dour|wally seck|thione seck|viviane chidid
Jamaican Dancehall:Jamaica:dancehall|bashment|jamaican dancehall|riddim:vybz kartel|popcaan|shenseea|spice|masicka|skillibeng|mavado
Jamaican Roots Reggae:Jamaica:roots reggae|one drop|rockers:bob marley|burning spear|chronixx|protoje|dennis brown
Trinidadian Dancehall:Trinidad & Tobago:trinibad|zess|trini dancehall:prince swanny|rebel sixx|plumpy boss|trinidad ghost
Soca:Trinidad & Tobago:soca|power soca|groovy soca|carnival road march|jab jab:machel montano|bunji garlin|kes|patrice roberts|voice
Bouyon:Dominica:bouyon|gwada bouyon:wck|triple kay|asa bantan|theomaa
Zouk:Martinique:zouk|zouk love|zouk retro:kassav'|jocelyne beroard|zouk machine|kaysha
Kompa:Haiti:kompa|konpa|compas direct|gouyad:carimi|t-vice|klass|harmonik|nu look
Dembow:Dominican Republic:dembow|dembow dominicano|mambo urbano:el alfa|chimbala|rochy rd|tokischa
Reggaeton:Puerto Rico:reggaeton|perreo|urbano latino:daddy yankee|don omar|wisin and yandel|bad bunny|ozuna
Baile Funk:Brazil:baile funk|funk carioca|mandelao|brega funk:mc kevinho|dennis dj|anitta|dj arana"""
DEFAULT_RULES = {g: {"country": c, "keywords": w.split("|"), "seed_artists": a.split("|")}
                 for g, c, w, a in (line.split(":") for line in _RULES.splitlines())}
MAX_RULES = 300


def get_genre_rules() -> dict[str, dict]:
    """{genre: {"country", "keywords", "seed_artists"}}: the built-in ones with the user's changes."""
    own = load_config().get("genre_rules")
    rules = {g: {k: list(v) if isinstance(v, list) else v for k, v in r.items()} for g, r in DEFAULT_RULES.items()}
    for g, r in own.items() if isinstance(own, dict) else ():
        if isinstance(r, dict):
            rules[str(g)] = {"country": str(r.get("country") or ""), **{
                k: [str(x) for x in r.get(k) or [] if str(x).strip()] for k in ("keywords", "seed_artists")}}
        else:
            rules.pop(g, None)  # taken away
    return rules


def set_genre_rules(change=None, remove: str = "", reset: bool = False) -> dict[str, dict]:
    """Change rules: ``change`` {genre: rule}, ``remove`` a genre, or ``reset`` them all. Only
    what differs from the built-in rules is stored."""
    c = load_config()
    own = {} if reset else dict(c.get("genre_rules") or {})
    if remove:
        own[remove] = None
    for genre, r in (change or {}).items():
        genre = re.sub(r"\s+", " ", str(genre)).strip()[:60]
        if not genre:
            raise ValueError("Give the genre a name.")
        country = str(r.get("country") or "").strip()
        if country and not country_named(country):
            raise ValueError(f"No such country: {country}")

        def words(field: str) -> list[str]:
            got = r.get(field) or []
            got = re.split(r"[,;\n]", got) if isinstance(got, str) else got
            return list(dict.fromkeys(x for w in got if (x := re.sub(r"\s+", " ", str(w)).strip()[:60])))[:200]
        own[genre] = {"country": country_named(country), "keywords": words("keywords"), "seed_artists": words("seed_artists")}
    own = {g: r for g, r in own.items() if r != DEFAULT_RULES.get(g) and (r or g in DEFAULT_RULES)}
    if len(own) > MAX_RULES:
        raise ValueError(f"There can be {MAX_RULES} genre rules at most.")
    c["genre_rules"] = own
    if not own:
        c.pop("genre_rules")
    save_config(c)
    return get_genre_rules()


def matching_rules(artist: str, words=(), country: str = "") -> dict[str, dict]:
    """The rules that fit a song, best first: its artist stands for the genre, a word in the
    title or tags names it, or the artist is from there."""
    rules, names = get_genre_rules(), set(_artists(artist))
    names |= {x for n in names for x in re.split(r"\s*(?:&|,|;|\band\b|\bfeat\.?|\bft\.?|\bx\b)\s*", n) if x}
    text = f" {re.sub(r'[^a-z0-9&]+', ' ', _plain(' | '.join(str(w) for w in words if w)))} "
    found = []
    for genre, r in rules.items():
        score = 4 * any(_plain(a) in names for a in r["seed_artists"]) + \
            2 * any(f" {re.sub(r'[^a-z0-9&]+', ' ', _plain(k)).strip()} " in text for k in r["keywords"]) + \
            bool(country and r["country"] == country)
        if score:
            found.append((score, genre))
    return {g: rules[g] for _, g in sorted(found, key=lambda x: -x[0])}


def seeded_genre(artist: str) -> str:
    """The genre this artist stands for in the rules, when it is only one."""
    names = set(_artists(artist))
    found = [g for g, r in get_genre_rules().items() if any(_plain(a) in names for a in r["seed_artists"])]
    return found[0] if len(found) == 1 else ""


GROUPING = ("country_genre", "flat_genre", "both")


def get_genre_world() -> dict:
    """What Settings → Global Genres & Countries shows."""
    c = load_config()
    tree = c.get("genre_tree") or c.get("default_genre_tree")
    tree = {str(k): [str(g) for g in v if str(g).strip()] for k, v in tree.items() if isinstance(v, list)} \
        if isinstance(tree, dict) and tree else {k: list(v) for k, v in DEFAULT_GENRE_TREE.items()}
    own = c.get("genre_aliases")
    mode = c.get("crate_grouping_mode")
    return {"tree": tree, "aliases": {str(k): str(v) for k, v in own.items()} if isinstance(own, dict) else {},
            "exceptions": [str(x) for x in c.get("genre_exceptions") or []],
            "link_country": c.get("link_country") is not False, "any_country": c.get("any_country") is not False,
            "grouping": mode if mode in GROUPING else GROUPING[0], "default": not c.get("genre_tree"),
            "regions": {x: region_of(x) for x in tree}}


def set_genre_world(tree=None, aliases=None, exceptions=None, link_country=None, any_country=None,
                    grouping=None, reset: bool = False) -> dict:
    c = load_config()
    if reset:
        for k in ("genre_tree", "allowed_genres", "genre_aliases", "genre_exceptions"):
            c.pop(k, None)
    if tree is not None:
        clean: dict[str, list[str]] = {}
        for country, genres in tree.items():
            name = country_named(country) or re.sub(r"\s+", " ", str(country)).strip()[:60]
            if name:
                clean[name] = list(dict.fromkeys(x for g in genres or [] if (x := re.sub(r"\s+", " ", str(g)).strip()[:60])))
        c["genre_tree"] = clean
        c["allowed_genres"] = sorted({g for v in clean.values() for g in v})
    if aliases is not None:
        c["genre_aliases"] = {_plain(k)[:60]: str(v).strip()[:60] for k, v in aliases.items() if str(k).strip() and str(v).strip()}
    if exceptions is not None:
        c["genre_exceptions"] = sorted({str(x).strip()[:60] for x in exceptions if str(x).strip()})
    if link_country is not None:
        c["link_country"] = bool(link_country)
    if any_country is not None:
        c["any_country"] = bool(any_country)
    if grouping is not None:
        if grouping not in GROUPING:
            raise ValueError(f"Unknown crate grouping: {grouping}")
        c["crate_grouping_mode"] = grouping
    save_config(c)
    return get_genre_world()


def region_of(country: str) -> str:
    for region, names in REGIONS.items():
        if country in names.split("|"):
            return region
    return "Asia" if country in _ASIA else "Oceania" if country in _OCEANIA else "Europe" if country in COUNTRIES else "Your own"


# ── names ───────────────────────────────────────────────────────────────────

def country_named(text) -> str:
    """"uganda", "Ugandan", "UG" → "Uganda"; "" when it names no country."""
    t = re.sub(r"\s*\(.*\)$", "", str(text or "")).strip()
    if len(t) == 2 and t.upper() in ISO and t.upper() == t:
        return ISO[t]
    found = _NAME_OF.get(_plain(t), "")
    if not found and ("," in t or "/" in t):  # "Nigeria / UK": the first one
        return country_named(re.split(r"[,/]", t)[0])
    if not found and t in load_config().get("genre_tree", {}):
        return t
    return found


def country_word(country: str) -> str:
    """The word before a country's genres: Uganda → Ugandan, Nigeria → Naija."""
    return COUNTRIES.get(country, country)


def _vocabulary() -> dict:
    """Everything a genre can be called, for the settings as they are now."""
    c, known = load_config(), _vocabulary.__dict__.setdefault("memo", {})
    stamp = repr([c.get(k) for k in ("genres", "genre_tree", "genre_aliases", "genre_exceptions", "link_country",
                                     "any_country", "genre_rules")]) + repr(get_genre_list())
    if known.get("stamp") == stamp:
        return known["v"]
    w = get_genre_world()
    whole = {}      # key → (country, full name) from the tree
    for country, genres in w["tree"].items():
        for g in genres:
            whole.setdefault(_key(g), (country, g))
    own_list = "genres" in c
    bases = {_key(g): g for g in ([] if own_list else [*_HOME, *BASE_GENRES])}
    for g in get_genre_list():
        bases.setdefault(_key(g), "Hip-Hop" if g == "Hip Hop" else g)
    own = {_key(k): v for k, v in w["aliases"].items()}
    names = {**{_key(k): v for k, v in DEFAULT_ALIASES.items()}, **own}
    words = {} if own_list else {_key(k): v for k, v in _BASE_ALIASES.items()}
    changed = c.get("genre_rules") or {}
    for g, r in get_genre_rules().items():
        if g not in changed and own_list and _key(g) not in bases:
            continue  # not a genre the user wants
        if _key(g) not in whole:
            bases.setdefault(_key(g), g)
        for k in map(_key, r["keywords"]):
            if k and k not in bases and k not in names and (g in changed or k not in words):
                words[k] = bases.get(_key(g), g)
    v = {**w, "whole": whole, "bases": bases, "names": names, "words": words, "own": own_list,
         "bare": {_key(x) for x in w["exceptions"]}}
    spoken = sorted({*map(_plain, bases.values()), *([] if own_list else map(_plain, _BASE_ALIASES)),
                     *map(_plain, w["aliases"]),
                     *(_plain(k) for r in get_genre_rules().values() for k in r["keywords"] if _key(k) in words)}, key=len, reverse=True)
    v["regex"] = re.compile(r"(?<![\w&'])(" + "|".join(
        re.escape(x).replace(r"\-", r"[\s\-]?").replace(r"\ ", r"[\s\-]?") for x in spoken if x) + r")(?![\w&'])")
    known.update(stamp=stamp, v=v)
    return v


# "SA Amapiano": in front of a genre these letters mean a country. As the code of a country
# on its own, SA is Saudi Arabia, but nobody writes its music that way.
_SHORT = {"SA": "South Africa", "S.A.": "South Africa", "ZA": "South Africa", "UG": "Uganda", "KE": "Kenya", "TZ": "Tanzania",
          "RW": "Rwanda", "NG": "Nigeria", "GH": "Ghana", "ZM": "Zambia", "ZW": "Zimbabwe"}
_SHORT_RX = re.compile(r"^(" + "|".join(re.escape(k) for k in _SHORT) + r")[\s\-]+(?=\w)")


def _spelled_out(genre: str, v: dict) -> str:
    """"SA House" → "South African House". A genre the user named so stays."""
    m = _SHORT_RX.match(genre)
    if not m or any(_key(genre) in v[k] for k in ("whole", "bases", "names")):
        return genre
    return f"{country_word(_SHORT[m[1]])} {genre[m.end():]}"


def format_country_genre(country: str, base_genre: str) -> str:
    """"Uganda" + "Reggae" → "Ugandan Reggae". A style named after its home keeps its
    name there ("Amapiano"), and abroad says where it is from ("Ugandan Amapiano")."""
    v, base = _vocabulary(), re.sub(r"\s+", " ", str(base_genre or "")).strip()
    country = country_named(country) or str(country or "").strip()
    if not base or not country or not v["link_country"] or _key(base) in v["bare"] or no_genre(base):
        return base
    base = {"hiphop": "Hip-Hop"}.get(_key(base), base)
    there = v["whole"].get(_key(base))
    if _HOME.get(base) == country or there and there[0] == country:
        return base
    m = _PREFIX.match(_plain(base))
    if m and m.end() < len(base):  # "UK Drill" from Ghana is "Ghana Drill"
        rest = base[m.end():].strip()
        base = rest if base not in _HOME or _key(rest) in v["bases"] else base
    if country not in v["tree"] and not v["any_country"]:
        return base
    full = f"{country_word(country)} {base}"
    known = v["words"].get(_key(full), "")
    if _HOME.get(known) == country:  # "Ghana Drill" has a name of its own
        return known
    return next((g for g in v["tree"].get(country, ()) if _key(g) == _key(full)), full)


def split_country_genre(genre: str) -> tuple[str, str]:
    """(country, base genre) of a name: "Ugandan Reggae" → ("Uganda", "Reggae")."""
    v, g = _vocabulary(), re.sub(r"\s+", " ", str(genre or "")).strip()
    if not g:
        return "", ""
    g = _spelled_out(g, v)
    if _HOME.get(g):
        return _HOME[g], g
    m = _PREFIX.match(_plain(g))
    if m and m.end() < len(_plain(g)):
        return _NAME_OF[m[1]], g[m.end():].strip()
    there = v["whole"].get(_key(g))
    if there:
        return there[0], g
    home = v["bases"].get(_key(g))
    return _HOME.get(home, ""), g


def _base_of(text: str, v: dict) -> str:
    """The kind of music a name means, without its country ("" when none fits)."""
    for part in [text, *re.split(r"\s*[/,;|]\s*", text)]:
        k = _key(part)
        if k in v["bases"]:
            return v["bases"][k]
        if k in v["words"]:
            return v["words"][k]
    found = v["regex"].findall(_plain(text))
    if found:
        k = _key(max(found, key=len))
        return v["bases"].get(k) or v["words"].get(k) or v["names"].get(k, "")
    return normalize_genre(text)


def normalize_country_genre(raw: str, country: str = "", words=()) -> dict:
    """{"country", "base", "genre"} from whatever a source calls it. ``country``: where the
    artist is from, when known; ``words``: titles, tags and channels that may say."""
    v = _vocabulary()
    raw = re.sub(r"\s+", " ", str(raw or "")).strip()
    raw = _spelled_out(v["names"].get(_key(raw), raw), v)
    told = country_named(country)
    if no_genre(raw):
        return {"country": told or country_from_words(words), "base": "", "genre": ""}
    exact = v["whole"].get(_key(raw))
    if exact and (not told or told == exact[0]) and (exact[1] in _HOME or _key(exact[1]) not in v["bases"]):
        said, base = split_country_genre(exact[1])
        return {"country": said or exact[0], "base": base, "genre": exact[1]}
    rest, said = raw, ""
    m = _PREFIX.match(_plain(raw))
    if m and _key(raw) not in v["bases"] and _key(raw) not in v["words"] and m.end() < len(raw):
        said, rest = _NAME_OF[m[1]], raw[m.end():]
    base = _base_of(rest, v)
    if not base:
        return {"country": said or told or country_from_words(words), "base": "", "genre": ""}
    if base in _HOME or not (m and said):
        inner = _PREFIX.match(_plain(base))
        if inner and base not in _HOME and inner.end() < len(base):
            said, base = said or _NAME_OF[inner[1]], base[inner.end():]
    # The artist's country counts most; a style's home is the last clue.
    country = told or said or country_from_words(words) or _HOME.get(base, "")
    return {"country": country, "base": base, "genre": format_country_genre(country, base) if country else base}


def country_from_words(words) -> str:
    """The country that titles, tags and channel names point to; "" when they name
    none, or several equally."""
    hits: dict[str, int] = {}
    for w in words or ():
        text = str(w or "")
        p = _plain(text)
        if not p:
            continue
        for code in re.findall(r"(?<![\w.])(UG|KE|RW|TZ|NG|GH|ZA|ZM|ZW|MW|BI|CD|CM|JM|TT)(?![\w.])", text):
            hits[ISO[code]] = hits.get(ISO[code], 0) + 2
        seen = set()
        for name in _WORDS_RX.findall(p):
            c = _NAME_OF.get(name) if name not in _AMBIGUOUS or p in (name, f"{name} music") else None
            c = c or _HINT_OF.get(name)
            if c and c not in seen:
                seen.add(c)
                hits[c] = hits.get(c, 0) + (3 if p == name else 2)
    if not hits:
        return ""
    top = sorted(hits.items(), key=lambda x: -x[1])
    return "" if len(top) > 1 and top[0][1] == top[1][1] else top[0][0]


_HINT_OF = {_plain(x): c for c, xs in _HINTS.items() for x in xs.split("|") if x not in _AMBIGUOUS}
_WORDS_RX = re.compile(r"(?<![\w&'])(" + "|".join(re.escape(x) for x in sorted(
    {*(n for n in _NAME_OF if len(n) > 2), *_HINT_OF}, key=len, reverse=True)) + r")(?![\w'])")


def country_genre_from_words(words) -> dict:
    """What the tags of a YouTube video say: the genre most of them name, and the country."""
    v, votes = _vocabulary(), {}
    for w in words or ():
        p = _plain(w)
        found = v["regex"].findall(p)
        if found:
            best = max(found, key=len)
            base = _base_of(best, v)
            if base:
                votes[base] = votes.get(base, 0) + (2 if _key(best) == _key(p) else 1)
    base = max(votes, key=lambda g: (votes[g], g in _HOME, len(g))) if votes else ""
    if base and v["own"]:
        base = genre_from_words(words)
    return normalize_country_genre(base, words=words)


# ── where an artist is from ─────────────────────────────────────────────────

def regional_styles() -> list[str]:
    """Every style with a home, and the names the user added, for prompts."""
    own = {split_country_genre(g)[1] for gs in get_genre_world()["tree"].values() for g in gs}
    return sorted({*_HOME, *BASE_GENRES, *own})


def _artists(artist: str) -> list[str]:
    name = _plain(artist)
    first = re.split(r"\s*(?:,|;|\bfeat\.?\b|\bft\.?\b|\bfeaturing\b|\bvs\.?\b|\bx\b|\bwith\b)\s*", name)[0].strip(" (")
    return list(dict.fromkeys(x for x in (name, first, re.split(r"\s+(?:&|and)\s+", first)[0]) if x))


def artist_country(artist: str) -> str:
    """Where an artist is from: looked up before, or well known. "" when not known."""
    for a in _artists(artist):
        saved = catalog().get(f"origin:{a}")
        if saved and saved.get("country"):
            return saved["country"]
        if a in ARTIST_COUNTRY:
            return ARTIST_COUNTRY[a]
    return ""


def remember_country(artist: str, country: str, sure: bool = False) -> None:
    """Kept for the artist's other songs. ``sure``: set by hand, or by a search."""
    names, country = _artists(artist), country_named(country) or country
    if not names or not country or names[0] in ("unknown artist", "various artists", "va"):
        return
    old = catalog().get(f"origin:{names[-1]}") or {}
    if sure or not old.get("country"):
        catalog()[f"origin:{names[-1]}"] = {"t": int(time.time()), "country": country, "sure": sure}


def _link() -> None:
    """Names from modules that use this one too. The package calls this once
    every module is loaded."""
    global genre_from_words, get_genre_list, normalize_genre
    from .taggers import genre_from_words, get_genre_list, normalize_genre
