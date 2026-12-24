/** ISO 3166-1 alpha-2 country/territory codes for Brand Protection search scope. */
const RAW_CODES =
  "AF AL DZ AS AD AO AI AQ AG AR AM AW AU AT AZ BS BH BD BB BY BE BZ BJ BM BT BO BA BW BV BR IO VG BN BG BF BI KH CM CA CV BQ KY CF TD CL CN CX CC CO KM CG CD CK CR HR CU CW CY CZ CI DK DJ DM DO EC EG SV GQ ER EE SZ ET FK FO FJ FI FR GF PF TF GA GM GE DE GH GI GR GL GD GP GU GT GG GN GW GY HT HM HN HK HU IS IN ID IR IQ IE IM IL IT JM JP JE JO KZ KE KI KW KG LA LV LB LS LR LY LI LT LU MO MG MW MY MV ML MT MH MQ MR MU YT MX FM MD MC MN ME MS MA MZ MM NA NR NP NL NC NZ NI NE NG NU NF KP MK MP NO OM PK PW PS PA PG PY PE PH PN PL PT PR QA RO RU RW RE WS SM SA SN RS SC SL SG SX SK SI SB SO ZA GS KR SS ES LK BL SH KN LC MF PM VC SD SR SJ SE CH SY ST TW TJ TZ TH TL TG TK TO TT TN TM TC TV TR UM VI UG UA AE GB US UY UZ VU VA VE VN WF EH YE ZM ZW AX";

export const GUARD_COUNTRY_CODES: string[] = RAW_CODES.split(" ");

let displayNamesCache: Map<string, Intl.DisplayNames | null> | null = null;

export function guardCountryName(code: string, locale: string): string {
  const key = String(code || "").trim().toUpperCase();
  if (!key) return "";
  try {
    if (typeof Intl === "undefined" || !("DisplayNames" in Intl)) return key;
    displayNamesCache ??= new Map();
    const tag = locale.toLowerCase().startsWith("ar") ? "ar" : "en";
    let names = displayNamesCache.get(tag);
    if (names === undefined) {
      names = new Intl.DisplayNames([tag], { type: "region" });
      displayNamesCache.set(tag, names);
    }
    if (!names) return key;
    const label = names.of(key);
    return label && label !== key ? label : key;
  } catch {
    return key;
  }
}

export function guardCountryLabel(code: string, locale: string): string {
  const key = String(code || "").trim().toUpperCase();
  const name = guardCountryName(key, locale);
  return name && name !== key ? `${name} (${key})` : key;
}
