from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from platform_app.config.settings import get_settings
from platform_app.services.data_service import (
    DataServiceClient,
    DataServiceError,
)
from platform_app.services.providers.google_maps import (
    GoogleMapsProvider,
)


# ============================================================
# Candidate model
# ============================================================


@dataclass
class BuilderCandidate:
    name: str

    maps_url: str | None = None
    website: str | None = None
    domain: str | None = None

    phones: list[str] = field(
        default_factory=list
    )
    emails: list[str] = field(
        default_factory=list
    )

    address: str | None = None
    city: str | None = None
    state: str | None = None
    country: str | None = None
    postal_code: str | None = None

    rating: float | None = None
    review_count: int | None = None
    place_id: str | None = None

    keyword: str | None = None
    matched_keywords: set[str] = field(
        default_factory=set
    )

    qualification_status: str = "pending"

    qualification_reasons: list[str] = field(
        default_factory=list
    )

    evidence: list[dict[str, Any]] = field(
        default_factory=list
    )


# ============================================================
# Normalization helpers
# ============================================================


def normalize_text(
    value: str | None,
) -> str:
    if not value:
        return ""

    value = value.lower().strip()

    value = re.sub(
        r"[^a-z0-9]+",
        " ",
        value,
    )

    return " ".join(
        value.split()
    )


def normalize_name(
    value: str | None,
) -> str:
    value = normalize_text(value)

    suffixes = (
        " private limited",
        " pvt ltd",
        " pvt limited",
        " limited",
        " ltd",
        " llp",
        " realty",
        " developers",
        " developer",
        " builders",
        " builder",
        " constructions",
        " construction",
        " real estate",
    )

    changed = True

    while changed:
        changed = False

        for suffix in suffixes:
            if value.endswith(suffix):
                value = value[
                    :-len(suffix)
                ].strip()

                changed = True
                break

    return value


def normalize_phone(
    value: str | None,
) -> str:
    if not value:
        return ""

    digits = "".join(
        character
        for character in value
        if character.isdigit()
    )

    if len(digits) > 10:
        digits = digits[-10:]

    return digits


def normalize_domain(
    value: str | None,
) -> str:
    if not value:
        return ""

    try:
        parsed = urlparse(value)

        host = (
            parsed.netloc
            or parsed.path
        ).lower()

        if host.startswith("www."):
            host = host[4:]

        return host.split(":")[0]

    except Exception:
        return ""


def normalize_address(
    value: str | None,
) -> str:
    return normalize_text(value)


# ============================================================
# Geography
# ============================================================


INDIAN_STATES_AND_UTS = (
    "andhra pradesh",
    "arunachal pradesh",
    "assam",
    "bihar",
    "chhattisgarh",
    "goa",
    "gujarat",
    "haryana",
    "himachal pradesh",
    "jharkhand",
    "karnataka",
    "kerala",
    "madhya pradesh",
    "maharashtra",
    "manipur",
    "meghalaya",
    "mizoram",
    "nagaland",
    "odisha",
    "punjab",
    "rajasthan",
    "sikkim",
    "tamil nadu",
    "telangana",
    "tripura",
    "uttar pradesh",
    "uttarakhand",
    "west bengal",
    "andaman and nicobar islands",
    "chandigarh",
    "dadra and nagar haveli and daman and diu",
    "delhi",
    "jammu and kashmir",
    "ladakh",
    "lakshadweep",
    "puducherry",
)


def extract_postal_code(
    address: str | None,
) -> str | None:
    if not address:
        return None

    match = re.search(
        r"\b\d{6}\b",
        address,
    )

    if not match:
        return None

    return match.group(0)


def extract_geography(
    address: str | None,
) -> tuple[
    str | None,
    str | None,
    str | None,
    str | None,
]:
    if not address:
        return (
            None,
            None,
            None,
            None,
        )

    parts = [
        part.strip()
        for part in address.split(",")
        if part.strip()
    ]

    normalized_parts = [
        normalize_text(part)
        for part in parts
    ]

    postal_code = extract_postal_code(
        address
    )

    country = None
    state = None
    city = None
    state_index = None

    for index in range(
        len(normalized_parts) - 1,
        -1,
        -1,
    ):
        part = normalized_parts[index]

        if part in {
            "india",
            "bharat",
        }:
            country = parts[index]
            break

    for index, part in enumerate(
        normalized_parts
    ):
        for state_name in (
            INDIAN_STATES_AND_UTS
        ):
            if (
                part == state_name
                or part.startswith(
                    f"{state_name} "
                )
            ):
                state = parts[index]

                if postal_code:
                    state = re.sub(
                        rf"\b{re.escape(postal_code)}\b",
                        "",
                        state,
                    ).strip(" ,")

                state_index = index
                break

        if state_index is not None:
            break

    if state_index is not None:

        for index in range(
            state_index - 1,
            -1,
            -1,
        ):
            value = normalize_text(
                parts[index]
            )

            if not value:
                continue

            if postal_code and re.fullmatch(
                r"\d{6}",
                value,
            ):
                continue

            if value in {
                "india",
                "bharat",
                "west",
                "east",
                "north",
                "south",
                "central",
            }:
                continue

            city = parts[index]
            break

    return (
        city,
        state,
        country,
        postal_code,
    )


# ============================================================
# Qualification vocabulary
# ============================================================


STRONG_BUILDER_TERMS = (
    "builder",
    "builders",
    "developer",
    "developers",
    "real estate developer",
    "real estate developers",
    "property developer",
    "property developers",
    "realty developer",
    "realty developers",
)


SUPPORTING_BUILDER_TERMS = (
    "construction company",
    "construction companies",
    "residential construction",
    "residential projects",
    "residential development",
    "property development",
    "real estate development",
    "housing development",
)


NON_BUILDER_TERMS = (
    "real estate agent",
    "real estate agency",
    "property agent",
    "property broker",
    "real estate broker",
    "brokerage",
    "consultant",
    "consultancy",
    "architect",
    "architecture",
    "architects",
    "interior designer",
    "interior design",
    "property management",
)


# ============================================================
# Identity resolution
# ============================================================


def identity_score(
    candidate: BuilderCandidate,
    existing: BuilderCandidate,
) -> float:

    if (
        candidate.place_id
        and existing.place_id
        and candidate.place_id
        == existing.place_id
    ):
        return 1.0

    score = 0.0

    candidate_phone_set = {
        normalize_phone(phone)
        for phone in candidate.phones
        if normalize_phone(phone)
    }

    existing_phone_set = {
        normalize_phone(phone)
        for phone in existing.phones
        if normalize_phone(phone)
    }

    if (
        candidate_phone_set
        & existing_phone_set
    ):
        score += 0.40

    candidate_domain = normalize_domain(
        candidate.website
        or candidate.domain
    )

    existing_domain = normalize_domain(
        existing.website
        or existing.domain
    )

    if (
        candidate_domain
        and existing_domain
        and candidate_domain
        == existing_domain
    ):
        score += 0.35

    candidate_name = normalize_name(
        candidate.name
    )

    existing_name = normalize_name(
        existing.name
    )

    if (
        candidate_name
        and existing_name
        and candidate_name
        == existing_name
    ):
        score += 0.35

    candidate_address = normalize_address(
        candidate.address
    )

    existing_address = normalize_address(
        existing.address
    )

    if (
        candidate_address
        and existing_address
        and candidate_address
        == existing_address
    ):
        score += 0.20

    return score


def candidate_matches(
    candidate: BuilderCandidate,
    existing_builders: list[BuilderCandidate],
) -> bool:

    for existing in existing_builders:

        if identity_score(
            candidate,
            existing,
        ) >= 0.50:
            return True

    return False


def candidate_matches_run(
    candidate: BuilderCandidate,
    accepted: list[BuilderCandidate],
) -> bool:

    return candidate_matches(
        candidate,
        accepted,
    )


# ============================================================
# Builder Discovery Service
# ============================================================


class BuilderDiscoveryService:

    SEARCH_QUERIES = (
        "real estate developers",
        "builders",
        "property developers",
        "real estate builders",
        "realty developers",
        "residential builders",
    )

    def __init__(self):

        self.settings = get_settings()

        self.maps = GoogleMapsProvider()

        # Data Service URL is supplied by Docker Compose
        # through the ATREAL_DATA_SERVICE_URL environment
        # variable.
                data_service_url = os.getenv(
            "ATREAL_DATA_SERVICE_URL"
        )

        data_service_api_key = os.getenv(
            "ATREAL_INTERNAL_API_KEY"
        )

        if not data_service_url:
            raise RuntimeError(
                "ATREAL_DATA_SERVICE_URL "
                "environment variable is not configured."
            )

        if not data_service_api_key:
            raise RuntimeError(
                "ATREAL_INTERNAL_API_KEY "
                "environment variable is not configured."
            )

        self.data_service = DataServiceClient(
            base_url=data_service_url,
            api_key=data_service_api_key,
        )

    # ========================================================
    # Main discovery operation
    # ========================================================

    async def discover(
        self,
        *,
        workspace_id: str,
        location: str,
        target_limit: int,
    ) -> dict:

        if not await self.maps.is_available():
            raise RuntimeError(
                "Google Maps provider is not configured."
            )

        if target_limit <= 0:
            raise ValueError(
                "target_limit must be greater than zero."
            )

        # ----------------------------------------------------
        # Load existing CRM builders.
        #
        # Data Service is the source of truth.
        # ----------------------------------------------------

        try:

            known_builders = (
                await self.data_service
                .get_known_builders(
                    workspace_id
                )
            )

        except DataServiceError as exc:

            raise RuntimeError(
                "Unable to load existing builders "
                "from Data Service."
            ) from exc

        # Data Service currently returns:
        #
        # {
        #     "builders": [
        #         {
        #             "name": "...",
        #             ...
        #         }
        #     ]
        # }
        #
        # Accept both "name" and "business_name"
        # for compatibility.

        existing_builders = [
            self._candidate_from_existing(
                builder
            )
            for builder in known_builders
            if (
                builder.get("business_name")
                or builder.get("name")
            )
        ]

        accepted: list[
            BuilderCandidate
        ] = []

        raw_results_count = 0
        duplicate_count = 0
        rejected_count = 0

        queries_used: list[str] = []

        discovery_exhausted = False

        # ----------------------------------------------------
        # Search Google Maps.
        # ----------------------------------------------------

        for query in self.SEARCH_QUERIES:

            if len(accepted) >= target_limit:
                break

            page_token = None
            first_page = True

            while True:

                if len(accepted) >= target_limit:
                    break

                results, next_token = (
                    await self.maps.search(
                        query=query,
                        location=location,
                        limit=min(
                            self.settings
                            .MAX_SEARCH_RESULTS_PER_PROVIDER,
                            20,
                        ),
                        page_token=page_token,
                    )
                )

                if first_page:

                    queries_used.append(
                        query
                    )

                    first_page = False

                raw_results_count += len(
                    results
                )

                for raw in results:

                    if len(accepted) >= target_limit:
                        break

                    if not raw.title:
                        rejected_count += 1
                        continue

                    candidate = (
                        self._candidate_from_raw(
                            raw=raw,
                            keyword=query,
                        )
                    )

                    # ----------------------------------------
                    # Check against existing CRM builders.
                    # ----------------------------------------

                    if candidate_matches(
                        candidate,
                        existing_builders,
                    ):

                        duplicate_count += 1
                        continue

                    # ----------------------------------------
                    # Same-run duplicate check.
                    # ----------------------------------------

                    if candidate_matches_run(
                        candidate,
                        accepted,
                    ):

                        duplicate_count += 1
                        continue

                    # ----------------------------------------
                    # Website enrichment.
                    # ----------------------------------------

                    await self._enrich_candidate(
                        candidate
                    )

                    # ----------------------------------------
                    # Check CRM again after enrichment.
                    #
                    # Website enrichment can reveal an
                    # additional phone/domain identity signal.
                    # ----------------------------------------

                    if candidate_matches(
                        candidate,
                        existing_builders,
                    ):

                        duplicate_count += 1
                        continue

                    # ----------------------------------------
                    # Same-run check again after enrichment.
                    # ----------------------------------------

                    if candidate_matches_run(
                        candidate,
                        accepted,
                    ):

                        duplicate_count += 1
                        continue

                    # ----------------------------------------
                    # Qualification.
                    # ----------------------------------------

                    qualifies = (
                        self._qualify_candidate(
                            candidate
                        )
                    )

                    if not qualifies:

                        candidate.qualification_status = (
                            "rejected"
                        )

                        rejected_count += 1
                        continue

                    candidate.qualification_status = (
                        "accepted"
                    )

                    accepted.append(
                        candidate
                    )

                if len(accepted) >= target_limit:
                    break

                if not next_token:
                    break

                page_token = next_token

            if len(accepted) >= target_limit:
                break

        # ----------------------------------------------------
        # Search exhausted before target was reached.
        # ----------------------------------------------------

        if len(accepted) < target_limit:
            discovery_exhausted = True

        return {
            "success": True,
            "agent": (
                "atreal_lead_capture_agent"
            ),
            "discovery_type": "builder",
            "workspace_id": workspace_id,
            "location": location,
            "requested": target_limit,
            "returned": len(accepted),
            "raw_results": raw_results_count,
            "duplicates_removed": duplicate_count,
            "rejected": rejected_count,
            "discovery_exhausted": (
                discovery_exhausted
            ),
            "providers_used": [
                "google_maps"
            ],
            "queries_used": queries_used,
            "builders": [
                self._serialize_candidate(
                    candidate
                )
                for candidate in accepted
            ],
        }

    # ========================================================
    # Existing Data Service builder → Candidate
    # ========================================================

    @staticmethod
    def _candidate_from_existing(
        builder: dict[str, Any],
    ) -> BuilderCandidate:

        phones = builder.get(
            "phones",
            [],
        ) or []

        if isinstance(
            phones,
            str,
        ):
            phones = [phones]

        emails = builder.get(
            "emails",
            [],
        ) or []

        if isinstance(
            emails,
            str,
        ):
            emails = [emails]

        website = builder.get(
            "website"
        )

        maps_url = (
            builder.get(
                "google_maps_url"
            )
            or builder.get(
                "maps_url"
            )
        )

        place_id = (
            builder.get(
                "google_place_id"
            )
            or builder.get(
                "place_id"
            )
        )

        name = (
            builder.get(
                "business_name"
            )
            or builder.get(
                "name"
            )
            or builder.get(
                "legal_name"
            )
            or ""
        )

        return BuilderCandidate(
            name=name,

            maps_url=maps_url,

            website=website,

            domain=(
                builder.get(
                    "domain"
                )
                or normalize_domain(
                    website
                )
                or None
            ),

            phones=list(phones),

            emails=list(emails),

            address=builder.get(
                "address"
            ),

            city=builder.get(
                "city"
            ),

            state=builder.get(
                "state"
            ),

            country=builder.get(
                "country"
            ),

            postal_code=builder.get(
                "postal_code"
            ),

            rating=builder.get(
                "rating"
            ),

            review_count=builder.get(
                "review_count"
            ),

            place_id=place_id,

            qualification_status="existing",
        )

    # ========================================================
    # Raw Google Maps → Candidate
    # ========================================================

    def _candidate_from_raw(
        self,
        *,
        raw,
        keyword: str,
    ) -> BuilderCandidate:

        website = getattr(
            raw,
            "website",
            None,
        )

        domain = getattr(
            raw,
            "domain",
            None,
        )

        if not domain:
            domain = normalize_domain(
                website
            )

        phone = getattr(
            raw,
            "phone",
            None,
        )

        (
            city,
            state,
            country,
            postal_code,
        ) = extract_geography(
            getattr(
                raw,
                "address",
                None,
            )
        )

        candidate = BuilderCandidate(
            name=raw.title.strip(),

            maps_url=getattr(
                raw,
                "url",
                None,
            ),

            website=website,

            domain=domain or None,

            phones=(
                [phone]
                if phone
                else []
            ),

            address=getattr(
                raw,
                "address",
                None,
            ),

            city=city,
            state=state,
            country=country,
            postal_code=postal_code,

            rating=getattr(
                raw,
                "rating",
                None,
            ),

            review_count=getattr(
                raw,
                "review_count",
                None,
            ),

            place_id=getattr(
                raw,
                "place_id",
                None,
            ),

            keyword=keyword,
        )

        candidate.matched_keywords.add(
            keyword
        )

        candidate.evidence.append(
            {
                "source_type": "google_maps",
                "source_url": candidate.maps_url,
                "field": "business_identity",
                "value": candidate.name,
                "reason": (
                    "Business discovered "
                    "through Google Maps."
                ),
            }
        )

        if candidate.website:

            candidate.evidence.append(
                {
                    "source_type": "google_maps",
                    "source_url": candidate.maps_url,
                    "field": "website",
                    "value": candidate.website,
                    "reason": (
                        "Website supplied by "
                        "Google Maps."
                    ),
                }
            )

        if candidate.address:

            candidate.evidence.append(
                {
                    "source_type": "google_maps",
                    "source_url": candidate.maps_url,
                    "field": "address",
                    "value": candidate.address,
                    "reason": (
                        "Business address supplied "
                        "by Google Maps."
                    ),
                }
            )

        if candidate.phones:

            candidate.evidence.append(
                {
                    "source_type": "google_maps",
                    "source_url": candidate.maps_url,
                    "field": "phone",
                    "value": candidate.phones[0],
                    "reason": (
                        "Business phone supplied "
                        "by Google Maps."
                    ),
                }
            )

        if candidate.city:

            candidate.evidence.append(
                {
                    "source_type": "google_maps",
                    "source_url": candidate.maps_url,
                    "field": "city",
                    "value": candidate.city,
                    "reason": (
                        "City extracted from "
                        "Google Maps address."
                    ),
                }
            )

        if candidate.state:

            candidate.evidence.append(
                {
                    "source_type": "google_maps",
                    "source_url": candidate.maps_url,
                    "field": "state",
                    "value": candidate.state,
                    "reason": (
                        "State extracted from "
                        "Google Maps address."
                    ),
                }
            )

        if candidate.country:

            candidate.evidence.append(
                {
                    "source_type": "google_maps",
                    "source_url": candidate.maps_url,
                    "field": "country",
                    "value": candidate.country,
                    "reason": (
                        "Country extracted from "
                        "Google Maps address."
                    ),
                }
            )

        if candidate.postal_code:

            candidate.evidence.append(
                {
                    "source_type": "google_maps",
                    "source_url": candidate.maps_url,
                    "field": "postal_code",
                    "value": candidate.postal_code,
                    "reason": (
                        "Postal code extracted from "
                        "Google Maps address."
                    ),
                }
            )

        return candidate

    # ========================================================
    # Website enrichment
    # ========================================================

    async def _enrich_candidate(
        self,
        candidate: BuilderCandidate,
    ) -> None:

        if not candidate.website:
            return

        try:

            timeout = httpx.Timeout(
                self.settings
                .SCRAPE_TIMEOUT_SECONDS
            )

            headers = {
                "User-Agent": (
                    "Mozilla/5.0 "
                    "(compatible; "
                    "ATREAL-BuilderDiscovery/1.0)"
                )
            }

            async with httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=True,
                headers=headers,
            ) as client:

                response = await client.get(
                    candidate.website
                )

                response.raise_for_status()

                content_type = (
                    response.headers
                    .get(
                        "content-type",
                        "",
                    )
                    .lower()
                )

                if "html" not in content_type:
                    return

                html = response.text

        except Exception as exc:

            candidate.evidence.append(
                {
                    "source_type": "website",
                    "source_url": candidate.website,
                    "field": "enrichment",
                    "value": None,
                    "reason": (
                        "Website enrichment failed: "
                        f"{type(exc).__name__}"
                    ),
                }
            )

            return

        soup = BeautifulSoup(
            html,
            "html.parser",
        )

        text = soup.get_text(
            " ",
            strip=True,
        )

        normalized_text = normalize_text(
            text
        )

        self._extract_emails(
            html,
            candidate,
        )

        self._extract_phones(
            text,
            candidate,
        )

        identity_name = normalize_name(
            candidate.name
        )

        identity_tokens = [
            token
            for token in identity_name.split()
            if len(token) >= 3
        ]

        matched_identity_tokens = [
            token
            for token in identity_tokens
            if token in normalized_text
        ]

        if matched_identity_tokens:

            candidate.evidence.append(
                {
                    "source_type": "website",
                    "source_url": candidate.website,
                    "field": "company_identity",
                    "value": candidate.name,
                    "reason": (
                        "Website contains company "
                        "identity terms."
                    ),
                }
            )

        positive_terms = [
            term
            for term in STRONG_BUILDER_TERMS
            if normalize_text(term)
            in normalized_text
        ]

        supporting_terms = [
            term
            for term in SUPPORTING_BUILDER_TERMS
            if normalize_text(term)
            in normalized_text
        ]

        if positive_terms:

            candidate.evidence.append(
                {
                    "source_type": "website",
                    "source_url": candidate.website,
                    "field": "builder_activity",
                    "value": ", ".join(
                        positive_terms
                    ),
                    "reason": (
                        "Website contains explicit "
                        "builder/developer terminology."
                    ),
                }
            )

        if supporting_terms:

            candidate.evidence.append(
                {
                    "source_type": "website",
                    "source_url": candidate.website,
                    "field": "supporting_activity",
                    "value": ", ".join(
                        supporting_terms
                    ),
                    "reason": (
                        "Website contains supporting "
                        "construction/development "
                        "terminology."
                    ),
                }
            )

        (
            city,
            state,
            country,
            postal_code,
        ) = extract_geography(
            candidate.address
        )

        candidate.city = city
        candidate.state = state
        candidate.country = country
        candidate.postal_code = postal_code

    # ========================================================
    # Email extraction
    # ========================================================

    @staticmethod
    def _extract_emails(
        html: str,
        candidate: BuilderCandidate,
    ) -> None:

        matches = re.findall(
            r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}",
            html,
            flags=re.IGNORECASE,
        )

        for email in matches:

            email = (
                email
                .lower()
                .strip()
            )

            if email in candidate.emails:
                continue

            candidate.emails.append(
                email
            )

            candidate.evidence.append(
                {
                    "source_type": "website",
                    "source_url": candidate.website,
                    "field": "email",
                    "value": email,
                    "reason": (
                        "Public email address "
                        "found on company website."
                    ),
                }
            )

    # ========================================================
    # Phone extraction
    # ========================================================

    @staticmethod
    def _extract_phones(
        text: str,
        candidate: BuilderCandidate,
    ) -> None:

        matches = re.findall(
            r"(?:\+91[\s-]?)?[6-9]\d{9}",
            text,
        )

        for phone in matches:

            normalized = normalize_phone(
                phone
            )

            if not normalized:
                continue

            if any(
                normalize_phone(existing)
                == normalized
                for existing in candidate.phones
            ):
                continue

            clean_phone = phone.strip()

            candidate.phones.append(
                clean_phone
            )

            candidate.evidence.append(
                {
                    "source_type": "website",
                    "source_url": candidate.website,
                    "field": "phone",
                    "value": clean_phone,
                    "reason": (
                        "Public phone number "
                        "found on company website."
                    ),
                }
            )

    # ========================================================
    # Builder qualification
    # ========================================================

    @staticmethod
    def _qualify_candidate(
        candidate: BuilderCandidate,
    ) -> bool:

        name_text = normalize_text(
            candidate.name
        )

        website_text = " ".join(
            normalize_text(
                str(
                    evidence.get(
                        "value"
                    )
                    or ""
                )
            )
            for evidence in candidate.evidence
            if evidence.get(
                "source_type"
            )
            == "website"
        )

        combined = (
            f"{name_text} "
            f"{website_text}"
        )

        strong_matches = [
            term
            for term in STRONG_BUILDER_TERMS
            if normalize_text(term)
            in combined
        ]

        supporting_matches = [
            term
            for term in SUPPORTING_BUILDER_TERMS
            if normalize_text(term)
            in combined
        ]

        negative_matches = [
            term
            for term in NON_BUILDER_TERMS
            if normalize_text(term)
            in combined
        ]

        if strong_matches:

            candidate.qualification_reasons.append(
                "Strong builder/developer evidence "
                "found: "
                f"{', '.join(strong_matches)}."
            )

            if supporting_matches:

                candidate.qualification_reasons.append(
                    "Supporting development evidence "
                    "found: "
                    f"{', '.join(supporting_matches)}."
                )

            return True

        if supporting_matches:

            if negative_matches:

                candidate.qualification_reasons.append(
                    "Candidate has supporting "
                    "construction/development evidence "
                    "but also has non-builder signals: "
                    f"{', '.join(negative_matches)}."
                )

            else:

                candidate.qualification_reasons.append(
                    "Only supporting construction/"
                    "development evidence was found; "
                    "no explicit builder/developer "
                    "identity was established."
                )

            return False

        if negative_matches:

            candidate.qualification_reasons.append(
                "Candidate appears to be a "
                "non-builder service: "
                f"{', '.join(negative_matches)}."
            )

            return False

        candidate.qualification_reasons.append(
            "No sufficient builder/developer "
            "evidence found."
        )

        return False

    # ========================================================
    # Serialization
    # ========================================================

    @staticmethod
    def _serialize_candidate(
        candidate: BuilderCandidate,
    ) -> dict:

        return {
            "business_name": candidate.name,
            "domain": candidate.domain,
            "website": candidate.website,
            "phones": candidate.phones,
            "emails": candidate.emails,
            "address": candidate.address,
            "city": candidate.city,
            "state": candidate.state,
            "country": candidate.country,
            "postal_code": candidate.postal_code,
            "place_id": candidate.place_id,
            "maps_url": candidate.maps_url,
            "rating": candidate.rating,
            "review_count": candidate.review_count,
            "qualification_status": (
                candidate.qualification_status
            ),
            "qualification_reasons": (
                candidate.qualification_reasons
            ),
            "matched_keyword": candidate.keyword,
            "matched_keywords": sorted(
                candidate.matched_keywords
            ),
            "provider": "google_maps",
            "provider_identifier": candidate.place_id,
            "evidence": candidate.evidence,
            "raw_data": {
                "business_name": candidate.name,
                "place_id": candidate.place_id,
                "maps_url": candidate.maps_url,
                "website": candidate.website,
                "domain": candidate.domain,
                "phones": candidate.phones,
                "emails": candidate.emails,
                "address": candidate.address,
                "city": candidate.city,
                "state": candidate.state,
                "country": candidate.country,
                "postal_code": candidate.postal_code,
                "rating": candidate.rating,
                "review_count": candidate.review_count,
            },
        }