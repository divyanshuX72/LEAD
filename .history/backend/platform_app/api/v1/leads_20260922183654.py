from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from platform_app.schemas.builder_discovery import (
    BuilderDiscoveryRequest,
    BuilderDiscoveryResponse,
)
from platform_app.services.builder_discovery_service import (
    BuilderDiscoveryService,
)
from platform_app.services.data_service import (
    DataServiceError,
)


router = APIRouter(
    prefix="/leads",
    tags=["Lead Capture"],
)


@router.post(
    "/builder-discovery",
    response_model=BuilderDiscoveryResponse,
)
async def discover_builders(
    request: BuilderDiscoveryRequest,
):
    service = BuilderDiscoveryService()

    try:
        # ----------------------------------------------------
        # 1. Discover builders.
        #
        # BuilderDiscoveryService:
        # - searches Google Maps
        # - checks existing CRM builders
        # - removes duplicates
        # - enriches websites
        # - qualifies builders
        #
        # At this point the returned builders are NEW
        # candidates that passed discovery.
        # ----------------------------------------------------

        result = await service.discover(
            workspace_id=request.workspace_id,
            location=request.location,
            target_limit=request.target_limit,
        )

        # ----------------------------------------------------
        # 2. Persist accepted builders through Data Service.
        #
        # IMPORTANT:
        # Lead Agent does NOT connect to MySQL.
        #
        # The flow remains:
        #
        # Lead Agent
        #     ↓ HTTP
        # Data Service
        #     ↓
        # MySQL
        # ----------------------------------------------------

        builders = result.get(
            "builders",
            [],
        )

        persisted_count = 0

        for builder in builders:

            payload: dict[str, Any] = {
                "workspace_id": request.workspace_id,

                "business_name": builder.get(
                    "business_name"
                ),

                "emails": builder.get(
                    "emails",
                    [],
                ),

                "phones": builder.get(
                    "phones",
                    [],
                ),

                "website": builder.get(
                    "website"
                ),

                "address": builder.get(
                    "address"
                ),

                "city": builder.get(
                    "city"
                ),

                "state": builder.get(
                    "state"
                ),

                "country": builder.get(
                    "country"
                ),

                "postal_code": builder.get(
                    "postal_code"
                ),

                "google_place_id": builder.get(
                    "place_id"
                ),

                "google_maps_url": builder.get(
                    "maps_url"
                ),

                "rating": builder.get(
                    "rating"
                ),

                "review_count": builder.get(
                    "review_count"
                ),

                "matched_keyword": builder.get(
                    "matched_keyword"
                ),

                "matched_keywords": builder.get(
                    "matched_keywords",
                    [],
                ),

                "source_primary": (
                    "google_maps"
                ),

                "source_url": builder.get(
                    "maps_url"
                ),

                "provider": builder.get(
                    "provider"
                ),

                "provider_identifier": builder.get(
                    "provider_identifier"
                ),

                "qualification_status": builder.get(
                    "qualification_status"
                ),

                "qualification_reasons": builder.get(
                    "qualification_reasons",
                    [],
                ),

                "evidence": builder.get(
                    "evidence",
                    [],
                ),

                "raw_data": builder.get(
                    "raw_data",
                    {},
                ),

                "quality_status": (
                    "qualified"
                ),
            }

            # Data Service performs the actual CRM
            # identity resolution and persistence.
            await service.data_service.create_lead(
                payload
            )

            persisted_count += 1

        # ----------------------------------------------------
        # 3. Add persistence information for observability.
        #
        # BuilderDiscoveryResponse may not expose this field,
        # so FastAPI/Pydantic will only return fields defined
        # by the response schema.
        # ----------------------------------------------------

        result["persisted_count"] = (
            persisted_count
        )

        return result

    except ValueError as exc:

        raise HTTPException(
            status_code=400,
            detail=str(exc),
        ) from exc

    except DataServiceError as exc:

        print(
            "[BuilderDiscovery API] "
            f"Data Service persistence failed: {exc}"
        )

        raise HTTPException(
            status_code=503,
            detail=(
                "Builder discovery succeeded, "
                "but CRM persistence through "
                "Data Service failed."
            ),
        ) from exc

    except RuntimeError as exc:

        raise HTTPException(
            status_code=503,
            detail=str(exc),
        ) from exc

    except Exception as exc:

        print(
            "[BuilderDiscovery API] "
            f"Discovery/persistence failed: {exc}"
        )

        raise HTTPException(
            status_code=500,
            detail=(
                "Builder discovery failed."
            ),
        ) from exc