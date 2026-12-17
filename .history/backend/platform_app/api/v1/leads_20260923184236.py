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


def _extract_lead_id(
    response: dict[str, Any],
) -> str | None:
    """
    Data Service normally returns lead_id directly.

    The additional fallbacks make the integration tolerant
    of equivalent response envelopes without changing the
    Data Service contract.
    """

    direct_id = response.get("lead_id")

    if isinstance(direct_id, str) and direct_id.strip():
        return direct_id.strip()

    direct_id = response.get("id")

    if isinstance(direct_id, str) and direct_id.strip():
        return direct_id.strip()

    lead = response.get("lead")

    if isinstance(lead, dict):
        nested_id = lead.get("id") or lead.get("lead_id")

        if (
            isinstance(nested_id, str)
            and nested_id.strip()
        ):
            return nested_id.strip()

    return None


@router.post(
    "/builder-discovery",
    response_model=BuilderDiscoveryResponse,
)
async def discover_builders(
    request: BuilderDiscoveryRequest,
):
    service = BuilderDiscoveryService()

    batch_id: str | None = None
    persisted_count = 0

    try:
        # --------------------------------------------------------
        # 1. CREATE DISCOVERY BATCH
        # --------------------------------------------------------
        #
        # The batch is created before discovery so the entire
        # execution has an operational record even if discovery
        # later fails.
        #
        # Keywords are populated when the discovery service
        # provides them through its result. The batch-result
        # records themselves carry matched_keyword metadata.
        #

        batch = await service.data_service.create_batch(
            workspace_id=request.workspace_id,
            location=request.location,
            target_limit=request.target_limit,
            keywords=[],
        )

        batch_id = batch.get("batch_id")

        if not isinstance(batch_id, str) or not batch_id:
            raise DataServiceError(
                "Data Service created the discovery batch "
                "but did not return a batch_id."
            )

        await service.data_service.update_batch(
            batch_id=batch_id,
            status="running",
        )

        # --------------------------------------------------------
        # 2. RUN BUILDER DISCOVERY
        # --------------------------------------------------------

        result = await service.discover(
            workspace_id=request.workspace_id,
            location=request.location,
            target_limit=request.target_limit,
        )

        builders = result.get("builders", [])

        raw_results_count = int(
            result.get("raw_results", 0)
        )

        duplicate_count = int(
            result.get("duplicates_removed", 0)
        )

        rejected_count = int(
            result.get("rejected", 0)
        )

        # --------------------------------------------------------
        # 3. PERSIST EACH ACCEPTED BUILDER
        # --------------------------------------------------------
        #
        # Lead/company persistence still goes exclusively through
        # Data Service.
        #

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
                "source_primary": "google_maps",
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
                "quality_status": "qualified",
            }

            lead_response = (
                await service.data_service.create_lead(
                    payload
                )
            )

            lead_id = _extract_lead_id(
                lead_response
            )

            if not lead_id:
                raise DataServiceError(
                    "Data Service created a lead but "
                    "did not return a lead_id."
                )

            # ----------------------------------------------------
            # 4. ATTACH LEAD TO DISCOVERY BATCH
            # ----------------------------------------------------

            await service.data_service.add_batch_result(
                batch_id=batch_id,
                lead_id=lead_id,
                matched_keyword=builder.get(
                    "matched_keyword"
                ),
                provider=builder.get(
                    "provider"
                ),
                provider_identifier=builder.get(
                    "provider_identifier"
                ),
                qualification_status=builder.get(
                    "qualification_status"
                ),
                qualification_reasons=builder.get(
                    "qualification_reasons",
                    [],
                ),
                matched_keywords=builder.get(
                    "matched_keywords",
                    [],
                ),
                evidence=builder.get(
                    "evidence",
                    [],
                ),
                raw_data=builder.get(
                    "raw_data",
                    {},
                ),
            )

            persisted_count += 1

        # --------------------------------------------------------
        # 5. COMPLETE BATCH
        # --------------------------------------------------------

        await service.data_service.update_batch(
            batch_id=batch_id,
            status="completed",
            raw_results_count=raw_results_count,
            final_count=persisted_count,
            duplicate_count=duplicate_count,
            rejected_count=rejected_count,
            completed=True,
        )

        # --------------------------------------------------------
        # 6. RETURN DISCOVERY RESPONSE
        # --------------------------------------------------------

        result["persisted_count"] = persisted_count
        result["batch_id"] = batch_id

        return result

    except ValueError as exc:

        if batch_id:
            try:
                await service.data_service.update_batch(
                    batch_id=batch_id,
                    status="failed",
                    final_count=persisted_count,
                )
            except Exception:
                pass

        raise HTTPException(
            status_code=400,
            detail=str(exc),
        ) from exc

    except DataServiceError as exc:

        print(
            "[BuilderDiscovery API] "
            f"Data Service failure: {exc}"
        )

        if batch_id:
            try:
                await service.data_service.update_batch(
                    batch_id=batch_id,
                    status="failed",
                    final_count=persisted_count,
                )
            except Exception as update_exc:
                print(
                    "[BuilderDiscovery API] "
                    "Failed to mark batch as failed: "
                    f"{update_exc}"
                )

        raise HTTPException(
            status_code=503,
            detail=(
                "Builder discovery ran, but persistence "
                "through Data Service failed."
            ),
        ) from exc

    except RuntimeError as exc:

        if batch_id:
            try:
                await service.data_service.update_batch(
                    batch_id=batch_id,
                    status="failed",
                    final_count=persisted_count,
                )
            except Exception:
                pass

        raise HTTPException(
            status_code=503,
            detail=str(exc),
        ) from exc

    except Exception as exc:

        print(
            "[BuilderDiscovery API] "
            f"Discovery/persistence failed: {exc}"
        )

        if batch_id:
            try:
                await service.data_service.update_batch(
                    batch_id=batch_id,
                    status="failed",
                    final_count=persisted_count,
                )
            except Exception as update_exc:
                print(
                    "[BuilderDiscovery API] "
                    "Failed to mark batch as failed: "
                    f"{update_exc}"
                )

        raise HTTPException(
            status_code=500,
            detail="Builder discovery failed.",
        ) from exc