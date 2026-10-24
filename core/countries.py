"""Names of countries (lower case, English, with the usual aliases) - the only strings the PARTIAL-leak rule accepts as "a clear geography" (D-089, audit M2).
Regions ("middle east", "mena", "levant", "arab world", "asia", "europe"), platforms ("telegram"), and anything the model invents are NOT in it, so they never justify an archive.
Palestine and Israel ARE listed on purpose: they are recognised as places, and the caller refuses to archive on them."""
# single-word names and explicit multi-word phrases: "south" or "and" alone are never accepted
_PHRASES = """
antigua and barbuda|bosnia and herzegovina|burkina faso|cabo verde|cape verde|central african republic|democratic republic of the congo|costa rica|czech republic|dominican republic|el salvador|
equatorial guinea|ivory coast|cote d'ivoire|marshall islands|north korea|north macedonia|papua new guinea|saint kitts and nevis|saint lucia|saint vincent and the grenadines|san marino|
sao tome and principe|saudi arabia|sierra leone|solomon islands|south africa|south korea|south sudan|sri lanka|timor-leste|east timor|trinidad and tobago|united arab emirates|united kingdom|
great britain|united states|united states of america|vatican city|viet nam|new zealand|russian federation|the netherlands|hong kong|puerto rico
"""
_SINGLE = """
afghanistan albania algeria andorra angola argentina armenia australia austria azerbaijan bahamas bahrain bangladesh barbados belarus belgium belize benin bhutan bolivia botswana brazil brunei
bulgaria burundi cambodia cameroon canada chad chile china colombia comoros congo croatia cuba cyprus czechia denmark djibouti dominica ecuador egypt eritrea estonia eswatini swaziland ethiopia
fiji finland france gabon gambia georgia germany ghana greece grenada guatemala guinea guinea-bissau guyana haiti honduras hungary iceland india indonesia iran iraq ireland israel italy jamaica
japan jordan kazakhstan kenya kiribati kosovo kuwait kyrgyzstan laos latvia lebanon lesotho liberia libya liechtenstein lithuania luxembourg madagascar malawi malaysia maldives mali malta
mauritania mauritius mexico micronesia moldova monaco mongolia montenegro morocco mozambique myanmar burma namibia nauru nepal netherlands holland nicaragua niger nigeria norway oman pakistan
palau palestine panama paraguay peru philippines poland portugal qatar romania russia rwanda samoa senegal serbia seychelles singapore slovakia slovenia somalia spain sudan suriname sweden
switzerland syria taiwan tajikistan tanzania thailand togo tonga tunisia turkey turkiye türkiye turkmenistan tuvalu uganda ukraine uae uk england scotland wales usa uruguay uzbekistan vanuatu venezuela
vietnam yemen zambia zimbabwe
"""
COUNTRIES = frozenset(w for w in _SINGLE.split()) | frozenset(p.replace("\n", "").strip() for p in _PHRASES.split("|") if p.strip())


def is_country(name):
    """True only for a whole-string country name (case and surrounding spaces ignored). "south" or "middle east" or "telegram" are not."""
    return isinstance(name, str) and name.strip().lower().rstrip(".") in COUNTRIES
