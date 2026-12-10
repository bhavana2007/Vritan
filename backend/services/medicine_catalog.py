"""Medicine catalogue provider abstraction, caching, verified imports, and staging synthetic fixtures."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timezone
import hashlib
import time
from typing import Any, Optional

from sqlalchemy import inspect
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, joinedload

from appointment_utils import get_current_ist_time
from medicine_models import (
    MedicineFormulation,
    MedicineIngredient,
    MedicinePriceObservation,
    MedicineProduct,
    PrescriptionAlternativeRequest,
)
from pharmacy_models import Pharmacy, PharmacyInventoryBatch
from services.medicine_normalization import build_formulation_key, detect_formulation_modifier


REQUIRED_CATALOG_TABLES = (
    "medicine_ingredients",
    "medicine_formulations",
    "medicine_products",
    "medicine_price_observations",
)


def get_catalog_status(db: Session) -> dict[str, Any]:
    """Check whether catalogue tables exist and hold active products without throwing on unmigrated DBs."""
    try:
        inspector = inspect(db.connection())
        existing = set(inspector.get_table_names())
        missing_tables = [t for t in REQUIRED_CATALOG_TABLES if t not in existing]
        has_requests_table = PrescriptionAlternativeRequest.__tablename__ in existing
        if missing_tables:
            return {
                "available": False,
                "status": "migration_pending",
                "missing_tables": missing_tables,
                "has_requests_table": has_requests_table,
                "active_products": 0,
                "message": "Medicine catalogue tables are not yet initialized in this database.",
            }
        active_count = db.query(MedicineProduct).filter(MedicineProduct.is_active.is_(True)).count()
        if active_count == 0:
            return {
                "available": False,
                "status": "empty_catalogue",
                "missing_tables": [],
                "has_requests_table": has_requests_table,
                "active_products": 0,
                "message": "No verified medicine catalogue entries are currently loaded.",
            }
        return {
            "available": True,
            "status": "ready",
            "missing_tables": [],
            "has_requests_table": has_requests_table,
            "active_products": active_count,
            "message": "Verified medicine catalogue available.",
        }
    except SQLAlchemyError as exc:
        return {
            "available": False,
            "status": "catalogue_error",
            "missing_tables": [],
            "has_requests_table": False,
            "active_products": 0,
            "message": f"Medicine catalogue unavailable ({type(exc).__name__}).",
        }


def _utc_now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _product_key(name: str, strength: str) -> str:
    canonical = "\\n".join(" ".join(part.casefold().split()) for part in (name, strength))
    return hashlib.sha256(canonical.encode()).hexdigest()


INDIAN_CATALOG_SOURCE_STATUS: list[dict[str, Any]] = [
    {
        "source_id": "pmbjp",
        "name": "PMBJP (Jan Aushadhi / PMBI)",
        "official_url": "https://janaushadhi.gov.in",
        "public_rest_api": False,
        "format": "Official Product & MRP PDF / authorized CSV import",
        "coverage": "2,400+ generic medicines and surgicals",
        "cost": "Free public dataset; no public JSON REST API",
        "integration_mode": "Verified catalogue import + explicitly labelled staging fixtures",
    },
    {
        "source_id": "nppa",
        "name": "NPPA Pharma Sahi Daam / IPDMS 2.0",
        "official_url": "https://nppaipdms.gov.in",
        "public_rest_api": False,
        "format": "IPDMS 2.0 CSV/PDF ceiling & retail price exports; data.gov.in OGD",
        "coverage": "NLEM scheduled ceiling prices and NPPA fixed retail prices",
        "cost": "Free public government data; no guaranteed unauthenticated REST API",
        "integration_mode": "Verified ceiling-price CSV import + explicitly labelled staging fixtures",
    },
    {
        "source_id": "cdsco_abdm",
        "name": "CDSCO SUGAM / ABDM India Drug Registry",
        "official_url": "https://drugregistry.abdm.gov.in",
        "public_rest_api": True,
        "format": "ABDM sandbox/production Drug Registry APIs (requires ABDM onboarding); SUGAM has no public REST API",
        "coverage": "Standardized active ingredients, formulations, and licensed approvals",
        "cost": "ABDM registration required; sandbox access gated by client credentials",
        "integration_mode": "Provider interface ready for ABDM Drug Registry / verified regulatory import",
    },
    {
        "source_id": "licensed_commercial",
        "name": "Licensed Indian Medicine Catalogue Providers (e.g., DrugSetu / CIMS / MIMS)",
        "official_url": None,
        "public_rest_api": True,
        "format": "Commercial REST JSON API",
        "coverage": "Comprehensive Indian brand MRPs, pack sizes, manufacturers",
        "cost": "Paid commercial license & per-request / subscription billing",
        "integration_mode": "Disabled by default (no billing/secrets enabled)",
    },
]


class MedicineCatalogProvider(ABC):
    """Abstract provider interface for verified medicine catalogues and pricing."""

    provider_name: str = "base"

    @abstractmethod
    def find_formulation_products(self, db: Session, formulation_key: str) -> list[dict[str, Any]]:
        """Return candidate products & verified price observations for an exact formulation key."""

    @abstractmethod
    def get_source_metadata(self) -> dict[str, Any]:
        """Return source provenance, live availability, and licensing metadata."""


class DatabaseCatalogProvider(MedicineCatalogProvider):
    """Cached database-backed provider serving verified catalogue imports and staging fixtures."""

    provider_name = "database_catalog"
    CACHE_TTL_SECONDS = 300

    _cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}

    @classmethod
    def invalidate_cache(cls) -> None:
        cls._cache.clear()

    def get_source_metadata(self) -> dict[str, Any]:
        return {
            "provider": self.provider_name,
            "mode": "cached_verified_catalog_and_staging_fixtures",
            "live_external_api": False,
        }

    def find_formulation_products(self, db: Session, formulation_key: str) -> list[dict[str, Any]]:
        status = get_catalog_status(db)
        if not status["available"]:
            return []
        now = time.monotonic()
        cached = self._cache.get(formulation_key)
        # Skip cross-session cache in unit tests when DB objects may change rapidly; use short TTL keyed by count
        formulation = (
            db.query(MedicineFormulation)
            .options(joinedload(MedicineFormulation.ingredient))
            .filter(MedicineFormulation.formulation_key == formulation_key)
            .first()
        )
        if not formulation:
            return []

        products = (
            db.query(MedicineProduct)
            .options(joinedload(MedicineProduct.price_observations))
            .filter(
                MedicineProduct.formulation_id == formulation.id,
                MedicineProduct.is_active.is_(True),
            )
            .all()
        )

        # Build cacheable summary (including DB count check)
        if cached and (now - cached[0] < self.CACHE_TTL_SECONDS) and len(cached[1]) == len(products):
            return cached[1]

        results: list[dict[str, Any]] = []
        for prod in products:
            verified_obs = [
                obs for obs in prod.price_observations
                if obs.is_verified and obs.pharmacy_id is None
            ]
            verified_obs.sort(key=lambda o: o.observed_at or datetime.min, reverse=True)
            latest_obs = verified_obs[0] if verified_obs else None

            unit_price = None
            pack_price = None
            mrp = None
            nppa_ceiling = None
            price_source = None
            price_updated_at = None
            is_synthetic = bool(prod.is_synthetic_staging)

            if latest_obs and prod.pack_size and prod.pack_size > 0:
                pack_price = round(float(latest_obs.pack_price_inr), 2)
                unit_price = round(float(latest_obs.unit_price_inr), 2)
                mrp = round(float(latest_obs.mrp_inr), 2) if latest_obs.mrp_inr is not None else None
                nppa_ceiling = (
                    round(float(latest_obs.nppa_ceiling_price_inr), 2)
                    if latest_obs.nppa_ceiling_price_inr is not None
                    else None
                )
                price_source = latest_obs.source_name
                price_updated_at = latest_obs.observed_at.isoformat() + "Z" if latest_obs.observed_at else None
                is_synthetic = is_synthetic or bool(latest_obs.is_synthetic_staging)

            results.append({
                "product_id": prod.id,
                "product_uid": prod.product_uid,
                "brand_name": prod.brand_name,
                "generic_name": prod.generic_name,
                "manufacturer": prod.manufacturer,
                "pack_size": prod.pack_size,
                "pack_unit": prod.pack_unit,
                "dosage_form": prod.dosage_form,
                "strength_display": prod.strength_display,
                "release_mechanism": prod.release_mechanism,
                "formulation_modifier": detect_formulation_modifier(f"{prod.brand_name} {prod.generic_name}"),
                "route": prod.route,
                "is_pmbjp": bool(prod.is_pmbjp),
                "pmbjp_drug_code": prod.pmbjp_drug_code,
                "cdsco_approved": bool(prod.cdsco_approved),
                "source": prod.source,
                "is_synthetic_staging": is_synthetic,
                "pack_price_inr": pack_price,
                "unit_price_inr": unit_price,
                "mrp_inr": mrp,
                "nppa_ceiling_price_inr": nppa_ceiling,
                "price_source": price_source,
                "price_last_updated": price_updated_at,
                "formulation": {
                    "id": formulation.id,
                    "formulation_key": formulation.formulation_key,
                    "active_ingredients": formulation.active_ingredients,
                    "is_combination": formulation.is_combination,
                    "therapeutic_equivalence_code": formulation.therapeutic_equivalence_code,
                    "equivalence_evidence": formulation.equivalence_evidence,
                    "substitution_allowed": formulation.substitution_allowed,
                    "restriction_note": formulation.restriction_note,
                    "ingredient": {
                        "canonical_name": formulation.ingredient.canonical_name,
                        "is_nti": formulation.ingredient.is_nti,
                        "is_biologic": formulation.ingredient.is_biologic,
                        "is_high_risk": formulation.ingredient.is_high_risk,
                        "substitution_restricted": formulation.ingredient.substitution_restricted,
                        "restriction_reason": formulation.ingredient.restriction_reason,
                    },
                },
            })

        self._cache[formulation_key] = (now, results)
        return results


class PharmacyInventoryCatalogProvider(MedicineCatalogProvider):
    """Queries live verified unexpired stock in registered pharmacies."""

    provider_name = "pharmacy_inventory"

    def get_source_metadata(self) -> dict[str, Any]:
        return {
            "provider": self.provider_name,
            "mode": "verified_pharmacy_batches",
            "live_external_api": False,
        }

    def find_formulation_products(self, db: Session, formulation_key: str) -> list[dict[str, Any]]:
        return []

    def check_pharmacy_availability(
        self,
        db: Session,
        *,
        product_id: int,
        brand_name: str,
        generic_name: str,
        strength_display: str,
    ) -> list[dict[str, Any]]:
        today = get_current_ist_time().date()
        candidate_keys = {
            _product_key(brand_name, strength_display),
            _product_key(brand_name, strength_display.replace(" ", "")),
            _product_key(generic_name, strength_display),
            _product_key(generic_name, strength_display.replace(" ", "")),
        }

        batches = (
            db.query(PharmacyInventoryBatch, Pharmacy)
            .join(Pharmacy, Pharmacy.id == PharmacyInventoryBatch.pharmacy_id)
            .filter(
                PharmacyInventoryBatch.product_key.in_(list(candidate_keys)),
                PharmacyInventoryBatch.expires_on >= today,
                PharmacyInventoryBatch.quantity_on_hand > 0,
                PharmacyInventoryBatch.is_deleted.is_(False),
                Pharmacy.is_active.is_(True),
                Pharmacy.is_deleted.is_(False),
                Pharmacy.verification_status.in_(["APPROVED", "VERIFIED"]),
            )
            .all()
        )

        by_pharmacy: dict[int, dict[str, Any]] = {}
        for batch, pharm in batches:
            entry = by_pharmacy.setdefault(
                pharm.id,
                {
                    "pharmacy_id": pharm.id,
                    "pharmacy_uid": pharm.pharmacy_uid,
                    "pharmacy_name": pharm.name,
                    "city": pharm.city,
                    "address": pharm.address,
                    "quantity_on_hand": 0,
                    "pharmacy_unit_price_inr": None,
                    "verified_stock": True,
                },
            )
            entry["quantity_on_hand"] += int(batch.quantity_on_hand)

        # Attach pharmacy-specific verified price observation if present
        if by_pharmacy:
            obs_rows = (
                db.query(MedicinePriceObservation)
                .filter(
                    MedicinePriceObservation.product_id == product_id,
                    MedicinePriceObservation.pharmacy_id.in_(list(by_pharmacy.keys())),
                    MedicinePriceObservation.is_verified.is_(True),
                )
                .order_by(MedicinePriceObservation.observed_at.desc())
                .all()
            )
            for obs in obs_rows:
                if obs.pharmacy_id in by_pharmacy and by_pharmacy[obs.pharmacy_id]["pharmacy_unit_price_inr"] is None:
                    by_pharmacy[obs.pharmacy_id]["pharmacy_unit_price_inr"] = round(float(obs.unit_price_inr), 2)

        return list(by_pharmacy.values())


class ExternalCatalogProvider(MedicineCatalogProvider):
    """Stub for future licensed external Indian medicine APIs (ABDM Drug Registry, DrugSetu, etc.)."""

    provider_name = "external_licensed_api"

    def get_source_metadata(self) -> dict[str, Any]:
        return {
            "provider": self.provider_name,
            "configured": False,
            "requires_license_or_onboarding": True,
            "sources": INDIAN_CATALOG_SOURCE_STATUS,
        }

    def find_formulation_products(self, db: Session, formulation_key: str) -> list[dict[str, Any]]:
        return []


def upsert_catalog_entry(
    db: Session,
    *,
    canonical_ingredient: str,
    active_ingredients: list[dict[str, Any]],
    dosage_form: str,
    route: str,
    release_mechanism: str,
    strength_display: str,
    brand_name: str,
    generic_name: str,
    manufacturer: str,
    pack_size: int,
    pack_unit: str,
    pack_price_inr: Optional[float],
    source: str,
    source_name: str,
    source_type: str,
    is_pmbjp: bool = False,
    pmbjp_drug_code: Optional[str] = None,
    nppa_ceiling_price_inr: Optional[float] = None,
    is_nti: bool = False,
    is_biologic: bool = False,
    is_high_risk: bool = False,
    substitution_restricted: bool = False,
    restriction_reason: Optional[str] = None,
    substitution_allowed: bool = True,
    equivalence_code: Optional[str] = "CDSCO-GEN-EQ",
    equivalence_evidence: Optional[str] = None,
    is_synthetic_staging: bool = True,
    formulation_modifier: str = "",
    observed_at: Optional[datetime] = None,
) -> MedicineProduct:
    """Idempotently insert/update a verified or staging medicine catalogue entry."""
    ing = db.query(MedicineIngredient).filter(MedicineIngredient.canonical_name == canonical_ingredient).first()
    if not ing:
        ing = MedicineIngredient(
            canonical_name=canonical_ingredient,
            inn_name=canonical_ingredient,
            is_nti=is_nti,
            is_biologic=is_biologic,
            is_high_risk=is_high_risk,
            substitution_restricted=substitution_restricted,
            restriction_reason=restriction_reason,
        )
        db.add(ing)
        db.flush()

    resolved_modifier = formulation_modifier or detect_formulation_modifier(f"{brand_name} {generic_name}")
    f_key = build_formulation_key(
        active_ingredients,
        dosage_form,
        route,
        release_mechanism,
        formulation_modifier=resolved_modifier,
    )
    form = db.query(MedicineFormulation).filter(MedicineFormulation.formulation_key == f_key).first()
    if not form:
        form = MedicineFormulation(
            ingredient_id=ing.id,
            formulation_key=f_key,
            active_ingredients=active_ingredients,
            is_combination=len(active_ingredients) > 1,
            dosage_form=dosage_form,
            route=route,
            release_mechanism=release_mechanism,
            strength_display=strength_display,
            therapeutic_equivalence_code=equivalence_code,
            equivalence_evidence=equivalence_evidence,
            substitution_allowed=substitution_allowed,
            restriction_note=restriction_reason,
        )
        db.add(form)
        db.flush()

    prod = (
        db.query(MedicineProduct)
        .filter(
            MedicineProduct.formulation_id == form.id,
            MedicineProduct.brand_name == brand_name,
            MedicineProduct.manufacturer == manufacturer,
        )
        .first()
    )
    if not prod:
        prod = MedicineProduct(
            formulation_id=form.id,
            brand_name=brand_name,
            generic_name=generic_name,
            manufacturer=manufacturer,
            pack_size=pack_size,
            pack_unit=pack_unit,
            dosage_form=dosage_form,
            strength_display=strength_display,
            release_mechanism=release_mechanism,
            route=route,
            is_pmbjp=is_pmbjp,
            pmbjp_drug_code=pmbjp_drug_code,
            cdsco_approved=True,
            source=source,
            is_synthetic_staging=is_synthetic_staging,
            is_active=True,
        )
        db.add(prod)
        db.flush()

    if pack_price_inr is not None and pack_size > 0:
        unit_price = round(float(pack_price_inr) / float(pack_size), 2)
        existing_obs = (
            db.query(MedicinePriceObservation)
            .filter(
                MedicinePriceObservation.product_id == prod.id,
                MedicinePriceObservation.pharmacy_id.is_(None),
                MedicinePriceObservation.source_name == source_name,
            )
            .first()
        )
        if not existing_obs:
            db.add(
                MedicinePriceObservation(
                    product_id=prod.id,
                    pharmacy_id=None,
                    pack_price_inr=round(float(pack_price_inr), 2),
                    unit_price_inr=unit_price,
                    mrp_inr=round(float(pack_price_inr), 2),
                    nppa_ceiling_price_inr=nppa_ceiling_price_inr,
                    source_name=source_name,
                    source_type=source_type,
                    is_verified=True,
                    is_synthetic_staging=is_synthetic_staging,
                    observed_at=observed_at or _utc_now_naive(),
                )
            )

    DatabaseCatalogProvider.invalidate_cache()
    return prod


def seed_staging_medicine_catalog(db: Session) -> int:
    """Seed explicitly labelled synthetic staging medicine catalogue fixtures (never real scraped prices)."""
    if db.query(MedicineProduct).count() > 0:
        return 0

    fixtures = [
        # 1. Paracetamol 650 mg Tablet IR (Originals + PMBJP + Low-cost Generics)
        dict(
            canonical_ingredient="Paracetamol",
            active_ingredients=[{"name": "Paracetamol", "strength_value": 650.0, "strength_unit": "mg"}],
            dosage_form="Tablet", route="Oral", release_mechanism="IR", strength_display="650 mg",
            brand_name="Dolo 650", generic_name="Paracetamol 650 mg", manufacturer="Micro Labs Ltd (Staging Fixture)",
            pack_size=15, pack_unit="tablets", pack_price_inr=33.0,
            source="BRAND_SYNTHETIC_FIXTURE", source_name="Synthetic Staging Reference MRP", source_type="brand_reference",
            equivalence_evidence="CDSCO approved IP monograph immediate-release oral tablet",
        ),
        dict(
            canonical_ingredient="Paracetamol",
            active_ingredients=[{"name": "Paracetamol", "strength_value": 650.0, "strength_unit": "mg"}],
            dosage_form="Tablet", route="Oral", release_mechanism="IR", strength_display="650 mg",
            brand_name="Jan Aushadhi Paracetamol 650 mg", generic_name="Paracetamol 650 mg", manufacturer="PMBI / BPPI (Staging Fixture)",
            pack_size=10, pack_unit="tablets", pack_price_inr=11.0,
            source="PMBJP_SYNTHETIC_FIXTURE", source_name="PMBJP Jan Aushadhi (Staging Fixture)", source_type="pmbjp",
            is_pmbjp=True, pmbjp_drug_code="PMBJP-SYN-101",
            equivalence_evidence="PMBJP IP bioequivalent generic immediate-release tablet",
        ),
        dict(
            canonical_ingredient="Paracetamol",
            active_ingredients=[{"name": "Paracetamol", "strength_value": 650.0, "strength_unit": "mg"}],
            dosage_form="Tablet", route="Oral", release_mechanism="IR", strength_display="650 mg",
            brand_name="Calpol 650", generic_name="Paracetamol 650 mg", manufacturer="GSK India (Staging Fixture)",
            pack_size=15, pack_unit="tablets", pack_price_inr=30.0,
            source="BRAND_SYNTHETIC_FIXTURE", source_name="NPPA Scheduled Ceiling (Staging Fixture)", source_type="nppa",
            nppa_ceiling_price_inr=34.5,
            equivalence_evidence="CDSCO approved IP monograph immediate-release oral tablet",
        ),
        # Paracetamol 500 mg Tablet IR (to verify strength mismatch exclusion!)
        dict(
            canonical_ingredient="Paracetamol",
            active_ingredients=[{"name": "Paracetamol", "strength_value": 500.0, "strength_unit": "mg"}],
            dosage_form="Tablet", route="Oral", release_mechanism="IR", strength_display="500 mg",
            brand_name="Jan Aushadhi Paracetamol 500 mg", generic_name="Paracetamol 500 mg", manufacturer="PMBI / BPPI (Staging Fixture)",
            pack_size=10, pack_unit="tablets", pack_price_inr=8.0,
            source="PMBJP_SYNTHETIC_FIXTURE", source_name="PMBJP Jan Aushadhi (Staging Fixture)", source_type="pmbjp",
            is_pmbjp=True, pmbjp_drug_code="PMBJP-SYN-102",
            equivalence_evidence="PMBJP IP bioequivalent generic immediate-release tablet",
        ),
        # 2. Amoxicillin 500 mg + Clavulanic Acid 125 mg Tablet IR (Combination!)
        dict(
            canonical_ingredient="Amoxicillin + Clavulanic Acid",
            active_ingredients=[
                {"name": "Amoxicillin", "strength_value": 500.0, "strength_unit": "mg"},
                {"name": "Clavulanic Acid", "strength_value": 125.0, "strength_unit": "mg"},
            ],
            dosage_form="Tablet", route="Oral", release_mechanism="IR", strength_display="500 mg + 125 mg",
            brand_name="Augmentin 625 Duo", generic_name="Amoxicillin 500 mg + Clavulanic Acid 125 mg", manufacturer="GSK India (Staging Fixture)",
            pack_size=10, pack_unit="tablets", pack_price_inr=200.0,
            source="BRAND_SYNTHETIC_FIXTURE", source_name="Synthetic Staging Reference MRP", source_type="brand_reference",
            equivalence_evidence="CDSCO approved fixed-dose beta-lactam combination tablet",
        ),
        dict(
            canonical_ingredient="Amoxicillin + Clavulanic Acid",
            active_ingredients=[
                {"name": "Amoxicillin", "strength_value": 500.0, "strength_unit": "mg"},
                {"name": "Clavulanic Acid", "strength_value": 125.0, "strength_unit": "mg"},
            ],
            dosage_form="Tablet", route="Oral", release_mechanism="IR", strength_display="500 mg + 125 mg",
            brand_name="Jan Aushadhi Amoxycillin + Clavulanic Acid 625 mg", generic_name="Amoxicillin 500 mg + Clavulanic Acid 125 mg", manufacturer="PMBI / BPPI (Staging Fixture)",
            pack_size=10, pack_unit="tablets", pack_price_inr=62.0,
            source="PMBJP_SYNTHETIC_FIXTURE", source_name="PMBJP Jan Aushadhi (Staging Fixture)", source_type="pmbjp",
            is_pmbjp=True, pmbjp_drug_code="PMBJP-SYN-201",
            equivalence_evidence="PMBJP NLEM fixed-dose generic equivalent (500 mg + 125 mg)",
        ),
        # 3. Amlodipine 5 mg Tablet IR
        dict(
            canonical_ingredient="Amlodipine",
            active_ingredients=[{"name": "Amlodipine", "strength_value": 5.0, "strength_unit": "mg"}],
            dosage_form="Tablet", route="Oral", release_mechanism="IR", strength_display="5 mg",
            brand_name="Amlong 5", generic_name="Amlodipine 5 mg", manufacturer="Micro Labs Ltd (Staging Fixture)",
            pack_size=15, pack_unit="tablets", pack_price_inr=45.0,
            source="BRAND_SYNTHETIC_FIXTURE", source_name="Synthetic Staging Reference MRP", source_type="brand_reference",
            equivalence_evidence="NLEM scheduled immediate-release calcium channel blocker",
        ),
        dict(
            canonical_ingredient="Amlodipine",
            active_ingredients=[{"name": "Amlodipine", "strength_value": 5.0, "strength_unit": "mg"}],
            dosage_form="Tablet", route="Oral", release_mechanism="IR", strength_display="5 mg",
            brand_name="Jan Aushadhi Amlodipine 5 mg", generic_name="Amlodipine 5 mg", manufacturer="PMBI / BPPI (Staging Fixture)",
            pack_size=10, pack_unit="tablets", pack_price_inr=7.0,
            source="PMBJP_SYNTHETIC_FIXTURE", source_name="PMBJP Jan Aushadhi (Staging Fixture)", source_type="pmbjp",
            is_pmbjp=True, pmbjp_drug_code="PMBJP-SYN-301",
            equivalence_evidence="PMBJP NLEM bioequivalent generic tablet",
        ),
        # 4. Metformin 500 mg Tablet IR vs SR (to test IR vs SR safety separation!)
        dict(
            canonical_ingredient="Metformin",
            active_ingredients=[{"name": "Metformin", "strength_value": 500.0, "strength_unit": "mg"}],
            dosage_form="Tablet", route="Oral", release_mechanism="IR", strength_display="500 mg",
            brand_name="Glycomet 500", generic_name="Metformin 500 mg", manufacturer="USV Pvt Ltd (Staging Fixture)",
            pack_size=20, pack_unit="tablets", pack_price_inr=44.0,
            source="BRAND_SYNTHETIC_FIXTURE", source_name="Synthetic Staging Reference MRP", source_type="brand_reference",
            equivalence_evidence="NLEM scheduled immediate-release biguanide tablet",
        ),
        dict(
            canonical_ingredient="Metformin",
            active_ingredients=[{"name": "Metformin", "strength_value": 500.0, "strength_unit": "mg"}],
            dosage_form="Tablet", route="Oral", release_mechanism="IR", strength_display="500 mg",
            brand_name="Jan Aushadhi Metformin 500 mg", generic_name="Metformin 500 mg", manufacturer="PMBI / BPPI (Staging Fixture)",
            pack_size=10, pack_unit="tablets", pack_price_inr=8.0,
            source="PMBJP_SYNTHETIC_FIXTURE", source_name="PMBJP Jan Aushadhi (Staging Fixture)", source_type="pmbjp",
            is_pmbjp=True, pmbjp_drug_code="PMBJP-SYN-401",
            equivalence_evidence="PMBJP NLEM bioequivalent immediate-release tablet",
        ),
        dict(
            canonical_ingredient="Metformin",
            active_ingredients=[{"name": "Metformin", "strength_value": 500.0, "strength_unit": "mg"}],
            dosage_form="Tablet", route="Oral", release_mechanism="SR", strength_display="500 mg",
            brand_name="Glycomet SR 500", generic_name="Metformin 500 mg SR", manufacturer="USV Pvt Ltd (Staging Fixture)",
            pack_size=20, pack_unit="tablets", pack_price_inr=52.0,
            source="BRAND_SYNTHETIC_FIXTURE", source_name="Synthetic Staging Reference MRP", source_type="brand_reference",
            substitution_allowed=False,
            restriction_reason="Modified-release (SR) formulations require explicit pharmacokinetic equivalence and clinician approval before substitution.",
            equivalence_evidence="Sustained-release matrix formulation; excluded from automatic substitution",
        ),
        # 5. Atorvastatin 10 mg Tablet IR
        dict(
            canonical_ingredient="Atorvastatin",
            active_ingredients=[{"name": "Atorvastatin", "strength_value": 10.0, "strength_unit": "mg"}],
            dosage_form="Tablet", route="Oral", release_mechanism="IR", strength_display="10 mg",
            brand_name="Atorva 10", generic_name="Atorvastatin 10 mg", manufacturer="Zydus Cadila (Staging Fixture)",
            pack_size=15, pack_unit="tablets", pack_price_inr=90.0,
            source="BRAND_SYNTHETIC_FIXTURE", source_name="Synthetic Staging Reference MRP", source_type="brand_reference",
            equivalence_evidence="NLEM scheduled immediate-release statin tablet",
        ),
        dict(
            canonical_ingredient="Atorvastatin",
            active_ingredients=[{"name": "Atorvastatin", "strength_value": 10.0, "strength_unit": "mg"}],
            dosage_form="Tablet", route="Oral", release_mechanism="IR", strength_display="10 mg",
            brand_name="Jan Aushadhi Atorvastatin 10 mg", generic_name="Atorvastatin 10 mg", manufacturer="PMBI / BPPI (Staging Fixture)",
            pack_size=10, pack_unit="tablets", pack_price_inr=12.0,
            source="PMBJP_SYNTHETIC_FIXTURE", source_name="PMBJP Jan Aushadhi (Staging Fixture)", source_type="pmbjp",
            is_pmbjp=True, pmbjp_drug_code="PMBJP-SYN-501",
            equivalence_evidence="PMBJP NLEM bioequivalent generic tablet",
        ),
        # 6. Pantoprazole 40 mg Tablet EC
        dict(
            canonical_ingredient="Pantoprazole",
            active_ingredients=[{"name": "Pantoprazole", "strength_value": 40.0, "strength_unit": "mg"}],
            dosage_form="Tablet", route="Oral", release_mechanism="EC", strength_display="40 mg",
            brand_name="Pan 40", generic_name="Pantoprazole 40 mg EC", manufacturer="Alkem Laboratories (Staging Fixture)",
            pack_size=15, pack_unit="tablets", pack_price_inr=150.0,
            source="BRAND_SYNTHETIC_FIXTURE", source_name="Synthetic Staging Reference MRP", source_type="brand_reference",
            equivalence_evidence="CDSCO approved gastro-resistant enteric-coated tablet",
        ),
        dict(
            canonical_ingredient="Pantoprazole",
            active_ingredients=[{"name": "Pantoprazole", "strength_value": 40.0, "strength_unit": "mg"}],
            dosage_form="Tablet", route="Oral", release_mechanism="EC", strength_display="40 mg",
            brand_name="Jan Aushadhi Pantoprazole 40 mg EC", generic_name="Pantoprazole 40 mg EC", manufacturer="PMBI / BPPI (Staging Fixture)",
            pack_size=10, pack_unit="tablets", pack_price_inr=14.0,
            source="PMBJP_SYNTHETIC_FIXTURE", source_name="PMBJP Jan Aushadhi (Staging Fixture)", source_type="pmbjp",
            is_pmbjp=True, pmbjp_drug_code="PMBJP-SYN-601",
            equivalence_evidence="PMBJP enteric-coated gastro-resistant bioequivalent tablet",
        ),
        # 7. Excluded High-Risk / NTI / Biologic examples (MUST NEVER auto-substitute!)
        dict(
            canonical_ingredient="Warfarin",
            active_ingredients=[{"name": "Warfarin", "strength_value": 5.0, "strength_unit": "mg"}],
            dosage_form="Tablet", route="Oral", release_mechanism="IR", strength_display="5 mg",
            brand_name="Warf 5", generic_name="Warfarin 5 mg", manufacturer="Cipla (Staging Fixture)",
            pack_size=30, pack_unit="tablets", pack_price_inr=96.0,
            source="BRAND_SYNTHETIC_FIXTURE", source_name="Synthetic Staging Reference MRP", source_type="brand_reference",
            is_nti=True, is_high_risk=True, substitution_restricted=True, substitution_allowed=False,
            restriction_reason="Narrow Therapeutic Index (NTI) anticoagulant: automatic generic substitution is clinically restricted.",
            equivalence_evidence="NTI exclusion applied",
        ),
        dict(
            canonical_ingredient="Levothyroxine",
            active_ingredients=[{"name": "Levothyroxine", "strength_value": 50.0, "strength_unit": "mcg"}],
            dosage_form="Tablet", route="Oral", release_mechanism="IR", strength_display="50 mcg",
            brand_name="Eltroxin 50", generic_name="Levothyroxine 50 mcg", manufacturer="GSK India (Staging Fixture)",
            pack_size=100, pack_unit="tablets", pack_price_inr=160.0,
            source="BRAND_SYNTHETIC_FIXTURE", source_name="Synthetic Staging Reference MRP", source_type="brand_reference",
            is_nti=True, substitution_restricted=True, substitution_allowed=False,
            restriction_reason="Narrow Therapeutic Index (NTI) thyroid hormone: brand consistency recommended unless physician approves titration.",
            equivalence_evidence="NTI exclusion applied",
        ),
        dict(
            canonical_ingredient="Insulin Glargine",
            active_ingredients=[{"name": "Insulin Glargine", "strength_value": 100.0, "strength_unit": "IU/ml"}],
            dosage_form="Injection", route="Subcutaneous", release_mechanism="LA", strength_display="100 IU/ml",
            brand_name="Lantus", generic_name="Insulin Glargine 100 IU/ml", manufacturer="Sanofi (Staging Fixture)",
            pack_size=1, pack_unit="vial", pack_price_inr=620.0,
            source="BRAND_SYNTHETIC_FIXTURE", source_name="Synthetic Staging Reference MRP", source_type="brand_reference",
            is_biologic=True, is_high_risk=True, substitution_restricted=True, substitution_allowed=False,
            restriction_reason="Biologic product: automatic substitution is prohibited without physician-led biosimilar switch protocol.",
            equivalence_evidence="Biologic exclusion applied",
        ),
        # 8. Liposomal vs Conventional Amphotericin B (High-risk non-interchangeable lipid vs deoxycholate injections!)
        dict(
            canonical_ingredient="Amphotericin B",
            active_ingredients=[{"name": "Amphotericin B", "strength_value": 50.0, "strength_unit": "mg"}],
            dosage_form="Injection", route="IV", release_mechanism="IR", strength_display="50 mg",
            formulation_modifier="liposomal",
            brand_name="Liposomal Amphotericin B 50 mg", generic_name="Amphotericin B (Liposomal) 50 mg", manufacturer="Staging Reference Injectable",
            pack_size=1, pack_unit="vial", pack_price_inr=5200.0,
            source="BRAND_SYNTHETIC_FIXTURE", source_name="Synthetic Staging Reference MRP", source_type="brand_reference",
            is_high_risk=True, substitution_restricted=True, substitution_allowed=False,
            restriction_reason="High-risk liposomal antifungal injection: NOT interchangeable with conventional Amphotericin B deoxycholate due to major differences in dosing (mg/kg) and nephrotoxicity. Specialist review required.",
            equivalence_evidence="High-risk lipid formulation; excluded from automatic substitution",
        ),
        dict(
            canonical_ingredient="Amphotericin B",
            active_ingredients=[{"name": "Amphotericin B", "strength_value": 50.0, "strength_unit": "mg"}],
            dosage_form="Injection", route="IV", release_mechanism="IR", strength_display="50 mg",
            formulation_modifier="conventional_deoxycholate",
            brand_name="Conventional Amphotericin B 50 mg", generic_name="Amphotericin B Deoxycholate 50 mg", manufacturer="Staging Reference Injectable",
            pack_size=1, pack_unit="vial", pack_price_inr=340.0,
            source="BRAND_SYNTHETIC_FIXTURE", source_name="Synthetic Staging Reference MRP", source_type="brand_reference",
            is_high_risk=True, substitution_restricted=True, substitution_allowed=False,
            restriction_reason="High-risk conventional Amphotericin B deoxycholate injection: high nephrotoxicity and infusion-reaction risk; NOT interchangeable with liposomal Amphotericin B. Specialist review required.",
            equivalence_evidence="High-risk conventional deoxycholate formulation; excluded from automatic substitution",
        ),
    ]

    for row in fixtures:
        upsert_catalog_entry(db, is_synthetic_staging=True, **row)
    db.commit()
    return len(fixtures)
