"""Google Business Profile attribute vocabulary, mapping and response parsing.

Google publishes attributes per location category/country through
``attributes.list``. That metadata is the authority for which attribute IDs
exist, their value type (BOOL / ENUM / URL / REPEATED_ENUM), and which enum
values are allowed. The static table below mirrors ``attributes.list`` (showAll
US/GB/SA snapshots) so MCP validation and tests work without a Google call;
the live metadata fetched on every push/UI load is always preferred.
"""
from __future__ import annotations

import re

STATIC_ATTRIBUTE_BOOL_IDS = frozenset(
    """
    accepts_alelo_meal_voucher accepts_cheque_apetiz_meal_voucher
    accepts_cheque_dejeuner_meal_voucher accepts_donations_during_crisis
    accepts_meal_coupons accepts_monetary_donations accepts_new_nhs_patients
    accepts_new_volunteers accepts_non_monetary_donations accepts_payment_plan
    accepts_prepayment_plan accepts_reservations accepts_sodexo_meal_voucher
    accepts_ticket_restaurant_meal_voucher accepts_vr_meal_voucher accepts_walk_ins
    affiliated_with_cbse_board affiliated_with_cisce_board
    allows_camping_vehicles_recreational allows_dogs_inside allows_dogs_offleash
    allows_dogs_outside allows_grilling allows_outside_food buys_goods_used
    can_play_eighteen_hole_course can_play_nine_hole_course has_admission_fee
    has_air_conditioning has_air_pump has_all_you_can_drink has_all_you_can_eat_always
    has_arcade_games has_area_play has_assisted_listening_devices has_atm
    has_auracast_broadcast_audio has_baggage_storage has_bakery has_bar_games
    has_bar_onsite has_barbecue_grill has_baseball_field has_basketball_court
    has_beach_access has_bedrock_bath has_bicycles_for_rent has_braille_menu
    has_business_center has_cabana_rental has_cabaret has_cafe has_camping_fee
    has_car_rental has_car_vacuum has_car_wash has_cash_advance has_catering
    has_cellular_service has_changing_tables has_check_cashing has_child_care
    has_childrens_menu has_concierge has_counter_service has_curbside_pickup
    has_cycling_lanes has_dancing has_day_use_private_bath has_deity_brahma_represented
    has_deity_durga_represented has_deity_hanuman_represented
    has_deity_krishna_represented has_deity_lakshmi_represented
    has_deity_mahavira_represented has_deity_neminatha_represented
    has_deity_parshvanatha_represented has_deity_rama_represented
    has_deity_rishabhanatha_represented has_deity_sai_baba_represented
    has_deity_shiva_represented has_deity_vishnu_represented has_delivery
    has_delivery_same_day has_discounts_for_active_military has_discounts_for_families
    has_discounts_for_kids has_dog_park has_dress_code has_drive_through
    has_driving_range has_elevator has_fireplace has_fitness_center has_free_air
    has_free_vacuums has_free_water_refills has_full_service_gas has_furniture_rental
    has_gensen_kakenagashi has_gift_shop has_go_karts has_golf_course has_golf_simulator
    has_grocery_pickup has_hand_car_wash has_hearing_loop has_high_chairs has_hiking
    has_hot_tub has_in_store_pickup has_in_store_shopping has_in_unit_washer_dryer
    has_iv_therapy has_karaoke_nights has_kid_friendly_activities has_lactation_space
    has_lazy_river has_lie_down_bath has_lifeguard has_live_music has_live_performances
    has_lockers has_matinees has_meal_service has_mechanic has_medication_disposal
    has_mini_golf has_movies_3D has_naloxone has_natural_onsen has_no_contact_delivery
    has_oil_change has_online_scheduling has_onsite_chapel has_onsite_convenience_store
    has_onsite_maintenance has_onsite_parking has_onsite_passport_photos
    has_onsite_services has_open_air_bath has_order_and_pay_ahead has_outdoor_services
    has_parking_garage_free has_parking_garage_paid has_parking_lot_free
    has_parking_lot_paid has_parking_street_free has_parking_street_paid
    has_parking_valet has_party_services has_passenger_loading_area has_petting_zoo
    has_pharmacy has_picnic_tables has_playground_slides has_playground_swings
    has_private_dining_room has_private_outdoor_space has_propane_exchange
    has_recycling_batteries has_recycling_clothing has_recycling_electronics
    has_recycling_glass_bottles has_recycling_household_hazardous_waste
    has_recycling_ink_cartridges has_recycling_light_bulbs has_recycling_metal_cans
    has_recycling_plastic_bags has_recycling_plastic_bottles has_recycling_plastic_foam
    has_rest_area has_restaurant has_restroom has_restroom_public has_restroom_unisex
    has_road_tax_payment_section has_running_water has_rv_electric_hookup
    has_rv_sewage_hookup has_rv_water_hookup has_salad_bar has_sauna has_seating
    has_seating_outdoors has_seating_rooftop has_secure_bicycle_storage
    has_service_assembly has_service_guarantee has_service_installation
    has_service_repair has_shower has_showers_public has_sing_alongs has_skateboard_area
    has_spa has_stadium_seating has_swimming_pool has_table_service has_takeout
    has_tennis_courts has_tent_site has_theater has_touch_tank has_tours_for_children
    has_towels has_transit_24_hours has_trivia_night has_video_visits
    has_volleyball_court has_wave_pool has_wheelchair_accessible_entrance
    has_wheelchair_accessible_parking has_wheelchair_accessible_restroom
    has_wheelchair_accessible_seating has_white_glove_service has_women_prayer_section
    has_x_ray is_black_owned is_owned_by_asian is_owned_by_disability
    is_owned_by_indigenous is_owned_by_latinx is_owned_by_lgbtq is_owned_by_veterans
    is_owned_by_women is_small_business is_smoke_free_property is_transgender_safespace
    local_specialty needs_volunteers_during_crisis offers_aadhaar_adult_enrollment
    offers_aadhaar_children_enrollment offers_aadhaar_demographic_info_updating
    offers_aadhaar_mobile_number_updating offers_aadhaar_updates offers_beverage
    offers_burial_service offers_cat_exam_prep offers_cbse_board_exam_prep
    offers_civil_services_exam_prep offers_compressed_natural_gas
    offers_cosmetic_dentistry offers_cremation_service offers_ctet_exam_prep
    offers_driver_license offers_emergency_service offers_employment_during_crisis
    offers_free_legal_help_during_crisis offers_free_products_services_during_crisis
    offers_gate_exam_prep offers_golf_carts offers_home_visits
    offers_ibps_clerk_exam_prep offers_ibps_rrb_exam_prep offers_icse_board_exam_prep
    offers_jee_exam_prep offers_jnvst_exam_prep offers_lic_aao_exam_prep
    offers_liquefied_petroleum_gas offers_membership offers_neet_exam_prep
    offers_online_appointments offers_online_classes offers_online_estimates
    offers_pediatric_care offers_pertamax_fuel offers_pertamina_dex_fuel
    offers_pollution_under_control_certification offers_postal_savings_account
    offers_prasad offers_refuge_during_crisis offers_sbi_clerk_exam_prep
    offers_sedation_dentistry offers_skincare offers_speed_post offers_ssc_cgl_exam_prep
    offers_ssc_government_exam_prep offers_tours offers_transportation_during_crisis
    offers_ugc_net_exam_prep offers_undercarriage_cleaning
    offers_upsc_government_exam_prep offers_vehicle_registration_certificate pay_check
    pay_credit_card pay_debit_card pay_epayment_aupay pay_epayment_dbarai
    pay_epayment_paypay pay_epayment_rakuten_pay pay_epayment_transit_ic
    pay_epayment_v_money pay_mobile_nfc pay_mobile_tez requires_appointments
    requires_cash_only requires_eligibility_verification requires_membership
    requires_reservations sells_clothing_for_men sells_clothing_for_women
    sells_cut_flowers sells_food_prepared sells_gas_diesel sells_gas_ethanol_free
    sells_goods_used sells_organic_products sells_shoes_for_children sells_shoes_for_men
    sells_shoes_for_women sells_toys_for_children serves_alcohol serves_beer
    serves_breakfast serves_brunch serves_cocktails serves_coffee serves_comfort_food
    serves_dessert serves_dine_in serves_dinner serves_food serves_food_at_bar
    serves_halal_food serves_happy_hour_drinks serves_happy_hour_food
    serves_late_night_food serves_liquor serves_lunch serves_organic serves_small_plates
    serves_vegan serves_vegetarian serves_vegetarian_only serves_wine
    suitable_for_watching_sports suitable_for_working_on_laptop welcomes_children
    welcomes_dogs welcomes_families welcomes_lgbtq welcomes_pets
    """.split()
)

STATIC_ATTRIBUTE_URL_IDS = frozenset(
    """
    url_appointment url_covid_19_info_page url_facebook url_facebook_messenger
    url_instagram url_inventory_search url_line url_linkedin url_menu url_order_ahead
    url_pinterest url_reservations url_shop_online url_text_messaging url_tiktok
    url_twitter url_whatsapp url_youtube
    """.split()
)

STATIC_ATTRIBUTE_ENUM_VALUES = {
    "body_wash_availability": ("ENUM", ("body_wash_unavailable", "body_wash_available", "body_wash_free", "body_wash_paid")),
    "cuisine_types": ("REPEATED_ENUM", ("american", "asian", "bengali", "chinese", "continental", "goan", "gujarati", "italian", "japanese", "maharashtrian", "mexican", "middle_eastern", "mughlai", "north_indian", "rajasthani", "south_indian", "thai")),
    "day_use_bath_towel_availability": ("ENUM", ("day_use_bath_towel_unavailable", "day_use_bath_towel_available", "day_use_bath_towel_free", "day_use_bath_towel_paid")),
    "day_use_hand_towel_availability": ("ENUM", ("day_use_hand_towel_unavailable", "day_use_hand_towel_available", "day_use_hand_towel_free", "day_use_hand_towel_paid")),
    "day_use_loungewear_availability": ("ENUM", ("day_use_loungewear_unavailable", "day_use_loungewear_available", "day_use_loungewear_free", "day_use_loungewear_paid")),
    "dish_types": ("REPEATED_ENUM", ("biryani", "burger", "chaat", "fast_food", "juice", "momo", "pizza")),
    "hair_conditioner_availability": ("ENUM", ("hair_conditioner_unavailable", "hair_conditioner_available", "hair_conditioner_free", "hair_conditioner_paid")),
    "hair_dryer_availability": ("ENUM", ("hair_dryer_unavailable", "hair_dryer_available", "hair_dryer_free", "hair_dryer_paid")),
    "kitchen_in_room": ("ENUM", ("kitchens_in_all_rooms", "kitchens_in_some_rooms")),
    "languages_spoken": ("REPEATED_ENUM", ("american_sign_language_used", "arabic_spoken", "cantonese_spoken", "english_spoken", "filipino_spoken", "french_spoken", "german_spoken", "haitian_creole_spoken", "hindi_spoken", "italian_spoken", "korean_spoken", "mandarin_spoken", "polish_spoken", "portuguese_spoken", "romanian_spoken", "russian_spoken", "spanish_spoken", "ukrainian_spoken", "vietnamese_spoken")),
    "onsen_water_types": ("REPEATED_ENUM", ("acidic_spring", "carbon_dioxide_spring", "carbonated_spring", "chloride_spring", "ferruginous_spring", "iodine_containing_spring", "radioactive_spring", "simple_spring", "sulphate_spring", "sulphur_spring")),
    "pay_credit_card_types_accepted": ("REPEATED_ENUM", ("american_express", "china_union_pay", "diners_club", "discover", "jcb", "mastercard", "visa")),
    "preferred_messaging_service": ("ENUM", ("facebook_messenger", "rcs_for_business", "text_messaging", "whatsapp")),
    "shampoo_availability": ("ENUM", ("shampoo_unavailable", "shampoo_available", "shampoo_free", "shampoo_paid")),
    "swimming_pool_offerings": ("REPEATED_ENUM", ("indoor_pool", "outdoor_pool")),
    "wheelchair_rental_offerings": ("REPEATED_ENUM", ("motorized_wheelchairs", "non_motorized_wheelchairs")),
    "wi_fi": ("ENUM", ("free_wi_fi", "paid_wi_fi")),
}

# Human labels the old Locations UI stored as local keys. They are kept as
# aliases so existing profile rows continue to map to real Google IDs.
LEGACY_ATTRIBUTE_SPECS: dict[str, dict] = {
    "wheelchair accessible entrance": {
        "id": "has_wheelchair_accessible_entrance", "type": "BOOL",
    },
    "wheelchair accessible parking": {
        "id": "has_wheelchair_accessible_parking", "type": "BOOL",
    },
    "wheelchair accessible restroom": {
        "id": "has_wheelchair_accessible_restroom", "type": "BOOL",
    },
    "wheelchair accessible seating": {
        "id": "has_wheelchair_accessible_seating", "type": "BOOL",
    },
    "free wifi": {
        "id": "wi_fi", "type": "ENUM",
        "map": {
            "yes": "free_wi_fi", "true": "free_wi_fi", "1": "free_wi_fi",
            "free": "free_wi_fi", "free_wi_fi": "free_wi_fi",
        },
    },
    "paid wifi": {
        "id": "wi_fi", "type": "ENUM",
        "map": {
            "yes": "paid_wi_fi", "true": "paid_wi_fi", "1": "paid_wi_fi",
            "paid": "paid_wi_fi", "paid_wi_fi": "paid_wi_fi",
        },
    },
    "wifi": {
        "id": "wi_fi", "type": "ENUM",
        "map": {
            "free": "free_wi_fi", "yes": "free_wi_fi", "true": "free_wi_fi",
            "free_wi_fi": "free_wi_fi", "paid": "paid_wi_fi",
            "paid_wi_fi": "paid_wi_fi",
        },
    },
    "outdoor seating": {"id": "has_seating_outdoors", "type": "BOOL"},
    "dine in": {"id": "serves_dine_in", "type": "BOOL"},
    "dine-in": {"id": "serves_dine_in", "type": "BOOL"},
    "takeout": {"id": "has_takeout", "type": "BOOL"},
    "takeaway": {"id": "has_takeout", "type": "BOOL"},
    "delivery": {"id": "has_delivery", "type": "BOOL"},
    "drive through": {"id": "has_drive_through", "type": "BOOL"},
    "drive-through": {"id": "has_drive_through", "type": "BOOL"},
    "accepts credit cards": {"id": "pay_credit_card", "type": "BOOL"},
    "accepts debit cards": {"id": "pay_debit_card", "type": "BOOL"},
    "accepts cash": {"id": "requires_cash_only", "type": "BOOL"},
    "accepts cash only": {"id": "requires_cash_only", "type": "BOOL"},
    "cash only": {"id": "requires_cash_only", "type": "BOOL"},
    "gender neutral restroom": {"id": "has_restroom_unisex", "type": "BOOL"},
    "gender-neutral restroom": {"id": "has_restroom_unisex", "type": "BOOL"},
    "family friendly": {"id": "welcomes_families", "type": "BOOL"},
    "family-friendly": {"id": "welcomes_families", "type": "BOOL"},
    "good for children": {"id": "welcomes_children", "type": "BOOL"},
    "good for kids": {"id": "welcomes_children", "type": "BOOL"},
    "free parking": {"id": "has_parking_lot_free", "type": "BOOL"},
    "free parking lot": {"id": "has_parking_lot_free", "type": "BOOL"},
    "paid parking": {"id": "has_parking_lot_paid", "type": "BOOL"},
    "paid parking lot": {"id": "has_parking_lot_paid", "type": "BOOL"},
    "street parking": {"id": "has_parking_street_free", "type": "BOOL"},
    "free street parking": {"id": "has_parking_street_free", "type": "BOOL"},
    "paid street parking": {"id": "has_parking_street_paid", "type": "BOOL"},
    "free parking garage": {"id": "has_parking_garage_free", "type": "BOOL"},
    "paid parking garage": {"id": "has_parking_garage_paid", "type": "BOOL"},
    "on-site parking": {"id": "has_onsite_parking", "type": "BOOL"},
    "on site parking": {"id": "has_onsite_parking", "type": "BOOL"},
    "pet friendly": {"id": "welcomes_dogs", "type": "BOOL"},
    "dogs allowed": {"id": "welcomes_dogs", "type": "BOOL"},
    "dogs allowed inside": {"id": "allows_dogs_inside", "type": "BOOL"},
    "dogs allowed outside": {"id": "allows_dogs_outside", "type": "BOOL"},
    "air conditioning": {"id": "has_air_conditioning", "type": "BOOL"},
    "live music": {"id": "has_live_music", "type": "BOOL"},
    "sports bar": {"id": "suitable_for_watching_sports", "type": "BOOL"},
    "good for watching sports": {
        "id": "suitable_for_watching_sports", "type": "BOOL",
    },
    "online appointments": {"id": "offers_online_appointments", "type": "BOOL"},
    "on site services": {"id": "has_onsite_services", "type": "BOOL"},
    "on-site services": {"id": "has_onsite_services", "type": "BOOL"},
    "onsite services": {"id": "has_onsite_services", "type": "BOOL"},
}

_TRUE = {"true", "yes", "1", "y", "on", "available", "offered"}
_FALSE = {"false", "no", "0", "n", "off", "unavailable", "not offered"}
_INVALID = object()
_DELETE = object()


def _normalise_key(value: str) -> str:
    text = str(value or "").strip().lower()
    if text.startswith("attributes/"):
        text = text.split("/", 1)[1]
    text = re.sub(r"[-_]+", " ", text)
    return " ".join(text.split())


_NORMALISED_LEGACY = {
    _normalise_key(key): spec for key, spec in LEGACY_ATTRIBUTE_SPECS.items()
}


def _humanize(value: str) -> str:
    return " ".join(part.capitalize() for part in str(value or "").replace("_", " ").split())


def _aliases_for(attr_id: str) -> list[str]:
    return sorted(
        {
            key
            for key, spec in LEGACY_ATTRIBUTE_SPECS.items()
            if spec.get("id") == attr_id
        }
    )


def _static_options(values: tuple[str, ...]) -> list[dict[str, str]]:
    return [{"value": value, "label": _humanize(value)} for value in values]


def _build_static_catalog() -> dict[str, dict]:
    catalog: dict[str, dict] = {}
    for attr_id in sorted(STATIC_ATTRIBUTE_BOOL_IDS):
        catalog[attr_id] = {
            "id": attr_id,
            "resource_name": f"attributes/{attr_id}",
            "display_name": _humanize(attr_id),
            "group": None,
            "value_type": "BOOL",
            "repeatable": False,
            "deprecated": False,
            "values": [],
            "aliases": _aliases_for(attr_id),
        }
    for attr_id in sorted(STATIC_ATTRIBUTE_URL_IDS):
        catalog[attr_id] = {
            "id": attr_id,
            "resource_name": f"attributes/{attr_id}",
            "display_name": _humanize(attr_id),
            "group": None,
            "value_type": "URL",
            "repeatable": False,
            "deprecated": False,
            "values": [],
            "aliases": _aliases_for(attr_id),
        }
    for attr_id, (value_type, values) in STATIC_ATTRIBUTE_ENUM_VALUES.items():
        catalog[attr_id] = {
            "id": attr_id,
            "resource_name": f"attributes/{attr_id}",
            "display_name": _humanize(attr_id),
            "group": None,
            "value_type": value_type,
            "repeatable": value_type == "REPEATED_ENUM",
            "deprecated": False,
            "values": _static_options(values),
            "aliases": _aliases_for(attr_id),
        }
    return catalog


_STATIC_CATALOG = _build_static_catalog()


def normalize_attribute_metadata(metadata: list[dict] | None) -> list[dict]:
    """Google ``AttributeMetadata`` -> the API/UI/build shape.

    Preserves Google's order and labels; BOOL values are handled by the UI
    as localized yes/no, while ENUM/REPEATED_ENUM carry their allowed value
    IDs and display labels from Google.
    """
    out: list[dict] = []
    seen: set[str] = set()
    for item in metadata or []:
        if not isinstance(item, dict):
            continue
        raw = str(item.get("parent") or item.get("name") or "").strip()
        attr_id = raw.split("/")[-1] if raw else ""
        if not attr_id or attr_id in seen:
            continue
        value_type = str(item.get("valueType") or "").upper()
        if value_type not in ("BOOL", "ENUM", "URL", "REPEATED_ENUM"):
            continue
        options: list[dict[str, str]] = []
        if value_type in ("ENUM", "REPEATED_ENUM"):
            option_seen: set[str] = set()
            for option in item.get("valueMetadata") or []:
                if not isinstance(option, dict):
                    continue
                raw_value = option.get("value")
                if raw_value is None or isinstance(raw_value, bool):
                    continue
                value = str(raw_value).strip()
                if not value or value in option_seen:
                    continue
                option_seen.add(value)
                options.append({
                    "value": value,
                    "label": str(option.get("displayName") or value).strip() or value,
                })
        display_name = str(item.get("displayName") or "").strip() or _humanize(attr_id)
        group = str(item.get("groupDisplayName") or "").strip() or None
        out.append({
            "id": attr_id,
            "resource_name": f"attributes/{attr_id}",
            "display_name": display_name,
            "group": group,
            "value_type": value_type,
            "repeatable": bool(item.get("repeatable")),
            "deprecated": bool(item.get("deprecated")),
            "values": options,
            "aliases": _aliases_for(attr_id),
        })
        seen.add(attr_id)
    return out


def catalog_from_metadata(metadata: list[dict] | None) -> dict[str, dict]:
    return {item["id"]: item for item in normalize_attribute_metadata(metadata)}


def resolve_attribute_id(
    raw_key: str,
    *,
    catalog: dict[str, dict] | None = None,
) -> str | None:
    """Resolve a local key/alias/Google ID to the canonical Google ID."""
    raw = str(raw_key or "").strip()
    if not raw:
        return None
    candidate = raw.split("/", 1)[1] if raw.lower().startswith("attributes/") else raw
    lookup = catalog if catalog is not None else _STATIC_CATALOG
    if candidate in lookup:
        return candidate
    if candidate in _STATIC_CATALOG:
        return candidate
    normalized = _normalise_key(raw)
    legacy = _NORMALISED_LEGACY.get(normalized)
    if legacy is not None:
        return str(legacy["id"])
    for item in lookup.values():
        if _normalise_key(str(item.get("display_name") or "")) == normalized:
            return str(item["id"])
        if _normalise_key(str(item.get("id") or "")) == normalized:
            return str(item["id"])
    return None


def _split_urls(value: str) -> list[str]:
    text = str(value or "").strip()
    if not text:
        return []
    return [
        part.strip()
        for part in re.split(r"\s*[\n,]\s*(?=https?://)", text, flags=re.IGNORECASE)
        if part.strip()
    ]


def _encode_attribute_value(
    info: dict,
    raw_value,
    legacy_spec: dict | None,
):
    value_type = str(info.get("value_type") or "").upper()
    resource = f"attributes/{info['id']}"
    if value_type == "BOOL":
        if isinstance(raw_value, bool):
            bool_value = raw_value
        else:
            token = str(raw_value if raw_value is not None else "").strip().lower()
            if token in _TRUE:
                bool_value = True
            elif token in _FALSE:
                bool_value = False
            else:
                return _INVALID
        return {"name": resource, "values": [bool_value]}

    if value_type == "URL":
        if isinstance(raw_value, bool):
            return _DELETE if not raw_value else _INVALID
        token = str(raw_value if raw_value is not None else "").strip()
        if not token:
            return _INVALID
        if token.lower() in _FALSE:
            return _DELETE
        urls = _split_urls(token)
        if not urls or (len(urls) > 1 and not info.get("repeatable")):
            return _INVALID
        normalized: list[str] = []
        for url in urls:
            # Google rejects plain http:// on URL attributes with
            # INVALID_ARGUMENT; upgrade instead of failing the whole push.
            if url.lower().startswith("http://"):
                url = "https://" + url[len("http://"):]
            if len(url) > 2048 or not url.lower().startswith("https://"):
                return _INVALID
            normalized.append(url)
        return {"name": resource, "uriValues": [{"uri": url} for url in normalized]}

    allowed = [
        str(option.get("value"))
        for option in (info.get("values") or [])
        if isinstance(option, dict) and option.get("value") is not None
    ]

    if value_type == "ENUM":
        if isinstance(raw_value, bool):
            token = "true" if raw_value else "false"
        else:
            token = str(raw_value if raw_value is not None else "").strip()
        if not token:
            return _INVALID
        if legacy_spec and legacy_spec.get("type") == "ENUM":
            mapped = (legacy_spec.get("map") or {}).get(token.lower())
            if mapped:
                token = mapped
        if token.lower() in _FALSE and not any(
            value.lower() == token.lower() for value in allowed
        ):
            return _DELETE
        match = next(
            (value for value in allowed if value.lower() == token.lower()), None
        )
        if match is None:
            return _INVALID
        return {"name": resource, "values": [match]}

    if value_type == "REPEATED_ENUM":
        if isinstance(raw_value, bool):
            return _DELETE if not raw_value else _INVALID
        token = str(raw_value if raw_value is not None else "").strip()
        if not token:
            return _INVALID
        if token.lower() in _FALSE:
            return _DELETE
        parts = [
            part.strip()
            for part in re.split(r"[,\n]", token)
            if part.strip()
        ]
        selected: list[str] = []
        for part in parts:
            if part.lower() in _FALSE:
                continue
            match = next(
                (value for value in allowed if value.lower() == part.lower()), None
            )
            if match is None:
                return _INVALID
            if match not in selected:
                selected.append(match)
        if not selected:
            return _DELETE
        unset = [value for value in allowed if value not in selected]
        return {
            "name": resource,
            "repeatedEnumValue": {"setValues": selected, "unsetValues": unset},
        }

    return _INVALID


def build_attributes(
    user_attrs: dict | None,
    *,
    metadata: list[dict] | None = None,
    previous: dict | None = None,
) -> tuple[list[dict], list[str], list[str], list[str]]:
    """Map local attributes to Google ``Attributes.attributes`` + FieldMask ids.

    Google's ``locations.updateAttributes`` body uses resource names
    ``attributes/<id>`` and raw typed values (``[true]`` for BOOL,
    ``["free_wi_fi"]`` for ENUM, ``uriValues`` for URL,
    ``repeatedEnumValue`` for REPEATED_ENUM). ``attributeMask`` carries
    ``attributes/<id>`` paths; previous ids missing locally are included in
    the mask with no body entry, which deletes them.

    Returns ``(entries, mask_ids, skipped_keys, unsupported_ids)``.
    ``skipped_keys`` are unknown keys or invalid values; ``unsupported_ids``
    are real Google IDs that this location's metadata does not offer (or
    marks deprecated). Both are surfaced to the merchant, never silently
    dropped.
    """
    catalog = (
        catalog_from_metadata(metadata)
        if metadata is not None
        else _STATIC_CATALOG
    )
    entries_by_id: dict[str, dict] = {}
    mask_ids: set[str] = set()
    skipped: list[str] = []
    unsupported: list[str] = []
    seen_ids: set[str] = set()

    for raw_key, raw_value in (user_attrs or {}).items():
        key = str(raw_key or "").strip()
        if not key:
            continue
        attr_id = resolve_attribute_id(key, catalog=catalog)
        if attr_id is None:
            skipped.append(key)
            continue
        info = catalog.get(attr_id)
        if info is None:
            unsupported.append(attr_id)
            seen_ids.add(attr_id)
            continue
        seen_ids.add(attr_id)
        if info.get("deprecated"):
            unsupported.append(attr_id)
            continue
        candidate = (
            key.split("/", 1)[1]
            if key.lower().startswith("attributes/")
            else key
        )
        key_is_canonical = (
            candidate == attr_id
            or _normalise_key(key) == _normalise_key(attr_id)
        )
        legacy_spec = (
            None if key_is_canonical else _NORMALISED_LEGACY.get(_normalise_key(key))
        )
        encoded = _encode_attribute_value(info, raw_value, legacy_spec)
        if encoded is _INVALID:
            skipped.append(key)
            continue
        if encoded is _DELETE:
            entries_by_id.pop(attr_id, None)
            mask_ids.add(attr_id)
            continue
        entries_by_id[attr_id] = encoded
        mask_ids.add(attr_id)

    for raw_key in (previous or {}):
        attr_id = resolve_attribute_id(str(raw_key or ""), catalog=catalog)
        if attr_id is None or attr_id in seen_ids:
            continue
        info = catalog.get(attr_id)
        if info is None or info.get("deprecated"):
            continue
        mask_ids.add(attr_id)

    return (
        list(entries_by_id.values()),
        sorted(mask_ids),
        skipped,
        sorted(set(unsupported)),
    )


def location_attributes(attributes: list[dict] | None) -> dict[str, str]:
    """Google ``locations.getAttributes`` response -> local canonical map.

    Keys are the Google attribute IDs (e.g. ``wi_fi``,
    ``has_wheelchair_accessible_entrance``, ``url_facebook``) and values are
    the strings the edit UI/push builder uses: ``yes``/``no`` for BOOL, raw
    enum IDs for ENUM, comma-separated IDs for REPEATED_ENUM, and URLs for
    URL attributes.
    """
    out: dict[str, str] = {}
    for attr in attributes or []:
        if not isinstance(attr, dict):
            continue
        raw_name = str(attr.get("name") or "").strip()
        if not raw_name:
            continue
        attr_id = raw_name.split("/")[-1]
        if not attr_id:
            continue
        raw_type = str(attr.get("valueType") or "").upper()

        repeated = attr.get("repeatedEnumValue")
        if isinstance(repeated, dict):
            set_values = [
                str(value).strip()
                for value in (repeated.get("setValues") or [])
                if str(value).strip()
            ]
            if set_values:
                out[attr_id] = ", ".join(dict.fromkeys(set_values))
            continue

        uris: list[str] = []
        top_uris = attr.get("uriValues")
        if isinstance(top_uris, list):
            for item in top_uris:
                if isinstance(item, dict) and str(item.get("uri") or "").strip():
                    uris.append(str(item["uri"]).strip())
                elif isinstance(item, str) and item.strip():
                    uris.append(item.strip())

        values = attr.get("values")
        if values is None:
            values = []
        elif not isinstance(values, list):
            values = [values]

        bool_value: bool | None = None
        strings: list[str] = []
        for value in values:
            if isinstance(value, bool):
                if bool_value is None:
                    bool_value = value
                continue
            if isinstance(value, str):
                text = value.strip()
                if not text:
                    continue
                lowered = text.lower()
                if lowered in ("true", "false"):
                    if bool_value is None:
                        bool_value = lowered == "true"
                    continue
                if raw_type == "URL" or re.match(
                    r"^(https?://|sms:|tel:|mailto:)", text, re.IGNORECASE
                ):
                    uris.append(text)
                else:
                    strings.append(text)
                continue
            if isinstance(value, dict):
                if "boolValue" in value:
                    if bool_value is None:
                        bool_value = bool(value["boolValue"])
                    continue
                if value.get("stringValue") is not None:
                    text = str(value["stringValue"]).strip()
                    if text:
                        strings.append(text)
                    continue
                nested_uris = value.get("uriValues")
                if isinstance(nested_uris, list):
                    for nested in nested_uris:
                        if isinstance(nested, dict) and str(nested.get("uri") or "").strip():
                            uris.append(str(nested["uri"]).strip())
                        elif isinstance(nested, str) and nested.strip():
                            uris.append(nested.strip())
                    continue
                if isinstance(value.get("uri"), str) and value["uri"].strip():
                    uris.append(value["uri"].strip())
                    continue
                if isinstance(value.get("value"), bool):
                    if bool_value is None:
                        bool_value = bool(value["value"])
                    continue
                if value.get("value") is not None:
                    text = str(value["value"]).strip()
                    if text:
                        strings.append(text)

        if uris:
            out[attr_id] = ", ".join(dict.fromkeys(uris))
            continue
        if raw_type == "BOOL" or (
            bool_value is not None and not strings and raw_type not in ("ENUM", "REPEATED_ENUM")
        ):
            if bool_value is not None:
                out[attr_id] = "yes" if bool_value else "no"
            continue
        if strings:
            out[attr_id] = ", ".join(dict.fromkeys(strings))
    return out
