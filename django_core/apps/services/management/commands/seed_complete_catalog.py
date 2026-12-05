import os
import shutil
from pathlib import Path
from django.conf import settings
from django.core.cache import cache
from django.core.management.base import BaseCommand
from django.utils.text import slugify
import cloudinary
import cloudinary.api
import cloudinary.uploader

from apps.locations.models import City, Zone
from apps.pricing.models import AddonPricing, ServicePricingRule
from apps.services.models import (
    Category,
    Service,
    ServiceAddon,
    ServiceAvailability,
    ServiceQuestion,
    ServiceQuestionOption,
    ServiceVariant,
    Subcategory,
)


CITIES_TO_SEED = [
    ("Delhi NCR", "Delhi"),
    ("Bangalore", "Karnataka"),
    ("Pune", "Maharashtra"),
    ("Noida", "Uttar Pradesh"),
    ("Greater Noida", "Uttar Pradesh"),
    ("Mumbai", "Maharashtra"),
    ("Hyderabad", "Telangana"),
    ("Gurgaon", "Haryana"),
]

DEFAULT_ZONES = ["Central", "North", "South", "East", "West"]

CATEGORY_DEFAULTS = {
    "ac-service": {
        "icon_name": "ac_unit",
        "description": "Split & Window AC foam-jet servicing, repair, gas refill, and installation.",
        "local_image": "ac-service.jpg",
    },
    "cleaning": {
        "icon_name": "cleaning_services",
        "description": "Full home deep cleaning, bathroom, kitchen, and sofa/carpet shampooing.",
        "local_image": "cleaning.jpg",
    },
    "maid-service": {
        "icon_name": "home",
        "description": "Verified daily maids, cooks, party helpers, and on-demand utensil cleaning.",
        "local_image": "cleaning.jpg",
    },
    "plumbing": {
        "icon_name": "plumbing",
        "description": "Tap, wash basin, toilet blockage, and flush tank repairs by certified plumbers.",
        "local_image": "plumbing.jpg",
    },
    "electrical": {
        "icon_name": "electrical_services",
        "description": "Ceiling fan, switchboard, light fixture, and inverter installation & repair.",
        "local_image": "electrical.jpg",
    },
    "vehicle-repair": {
        "icon_name": "two_wheeler",
        "description": "Doorstep two-wheeler and car servicing, breakdown assistance, and AC gas refill.",
        "local_image": "mechanic.jpg",
    },
    "home-appliance-repair": {
        "icon_name": "kitchen",
        "description": "Washing machine, refrigerator, RO purifier, and geyser doorstep diagnostics & repair.",
        "local_image": "ac-service.jpg",
    },
}

# Instant chores & additional services preserved from frontend catalog snapshot
EXTRA_CATALOG_ITEMS = [
    {
        "category_slug": "ac-service",
        "subcategory_name": "Split AC",
        "service": {
            "name": "AC Deep Clean",
            "slug": "ac-deep-clean",
            "desc": "Foam-jet AC deep clean removing mold, dust, and foul odor for faster cooling.",
            "starting_price": 499,
            "duration": 45,
            "variants": ["Split AC", "Window AC"],
            "addons": [("AC Gas Refill", 2500, 30)],
            "questions": [("AC Type?", ["Split AC", "Window AC"])],
            "prices": {"Delhi NCR": 499, "Bangalore": 549, "Pune": 459, "Noida": 499, "Greater Noida": 499},
        },
    },
    {
        "category_slug": "ac-service",
        "subcategory_name": "Split AC",
        "service": {
            "name": "AC Deep Cleaning & Service",
            "slug": "ac-deep-cleaning",
            "desc": "Comprehensive preventive AC servicing, indoor coil wash, drain flush, and pressure check.",
            "starting_price": 499,
            "duration": 50,
            "variants": ["1 - 1.5 Ton", "2 Ton & Above"],
            "addons": [("Anti-Rust Coating", 500, 15)],
            "questions": [("Issue noticed?", ["Routine service", "Low cooling", "Water dripping"])],
            "prices": {"Delhi NCR": 499, "Bangalore": 549, "Pune": 459, "Noida": 499, "Greater Noida": 499},
        },
    },
    {
        "category_slug": "cleaning",
        "subcategory_name": "Full Home Cleaning",
        "service": {
            "name": "Premium Home Cleaning",
            "slug": "premium-home-cleaning",
            "desc": "Sparkling mechanized sanitization and deep detailing for living rooms, bedrooms, and kitchen.",
            "starting_price": 1299,
            "duration": 180,
            "variants": ["1 BHK", "2 BHK", "3 BHK"],
            "addons": [("Balcony Wash", 300, 20), ("Fridge Interior Clean", 350, 25)],
            "questions": [("Home size?", ["1 BHK", "2 BHK", "3+ BHK"])],
            "prices": {"Delhi NCR": 1299, "Bangalore": 1499, "Pune": 1199, "Noida": 1299, "Greater Noida": 1299},
        },
    },
    {
        "category_slug": "maid-service",
        "subcategory_name": "On-Demand Helpers",
        "service": {
            "name": "Sweeping & Mopping",
            "slug": "sweeping-mopping",
            "desc": "Quick 15-minute arrival trained house-help for thorough sweeping and disinfectant floor mopping.",
            "starting_price": 199,
            "duration": 45,
            "variants": ["Up to 2 BHK", "3 BHK", "4+ BHK / Villa"],
            "addons": [("Balcony Sweeping & Wash", 99, 15)],
            "questions": [("Floor type?", ["Tiles / Marble", "Wooden Flooring", "Mixed"])],
            "prices": {"Delhi NCR": 199, "Bangalore": 229, "Pune": 179, "Noida": 199, "Greater Noida": 199},
        },
    },
    {
        "category_slug": "maid-service",
        "subcategory_name": "On-Demand Helpers",
        "service": {
            "name": "Kitchen Meal Prep & Cooking",
            "slug": "kitchen-meal-prep-cooking",
            "desc": "Instant home-style meal prep, chopping, roti making, and fresh cooking by verified cooks.",
            "starting_price": 299,
            "duration": 60,
            "variants": ["1 Meal (1-2 People)", "1 Meal (3-5 People)", "Party Prep"],
            "addons": [("After-Cook Utensil Rinse", 120, 20)],
            "questions": [("Dietary preference?", ["Vegetarian", "Non-Vegetarian", "Jain"])],
            "prices": {"Delhi NCR": 299, "Bangalore": 349, "Pune": 279, "Noida": 299, "Greater Noida": 299},
        },
    },
    {
        "category_slug": "maid-service",
        "subcategory_name": "On-Demand Helpers",
        "service": {
            "name": "Bathroom Deep Sanitization",
            "slug": "bathroom-deep-sanitization",
            "desc": "Quick disinfectant scrub of washbasin, WC, shower fixtures, and bathroom tiles.",
            "starting_price": 249,
            "duration": 45,
            "variants": ["1 Bathroom", "2 Bathrooms", "3 Bathrooms"],
            "addons": [("Mirror & Glass Descaling", 99, 10)],
            "questions": [("Number of bathrooms?", ["1", "2", "3+"])],
            "prices": {"Delhi NCR": 249, "Bangalore": 279, "Pune": 229, "Noida": 249, "Greater Noida": 249},
        },
    },
    {
        "category_slug": "maid-service",
        "subcategory_name": "On-Demand Helpers",
        "service": {
            "name": "Dusting & Surface Wiping",
            "slug": "dusting-surface-wiping",
            "desc": "Microfiber dusting of shelves, electronics, ceiling fans, window sills, and furniture.",
            "starting_price": 169,
            "duration": 40,
            "variants": ["1-2 Bedrooms", "3+ Bedrooms"],
            "addons": [("Window Track Dusting", 99, 15)],
            "questions": [("Focus area?", ["Living & Dining", "Full House"])],
            "prices": {"Delhi NCR": 169, "Bangalore": 199, "Pune": 149, "Noida": 169, "Greater Noida": 169},
        },
    },
    {
        "category_slug": "maid-service",
        "subcategory_name": "On-Demand Helpers",
        "service": {
            "name": "Laundry & Clothes Folding",
            "slug": "laundry-clothes-folding",
            "desc": "Washing machine load handling, hanging, neat cupboard folding, and wardrobe organizing.",
            "starting_price": 189,
            "duration": 45,
            "variants": ["Up to 15 Clothes", "15-30 Clothes", "Full Family Basket"],
            "addons": [("Cupboard Re-organizing", 149, 20)],
            "questions": [("Service needed?", ["Fold & Organize Only", "Wash + Dry + Fold"])],
            "prices": {"Delhi NCR": 189, "Bangalore": 219, "Pune": 169, "Noida": 189, "Greater Noida": 189},
        },
    },
]


class Command(BaseCommand):
    help = "Seed all cities, zones, categories, subcategories, services, variants, addons, questions, pricing rules, and upload catalog images to Cloudinary."

    def add_arguments(self, parser):
        parser.add_argument(
            "--images-dir",
            type=str,
            default="",
            help="Optional directory containing local <slug>.jpg/.png images (falls back to YetzoFrontend/public/images).",
        )
        parser.add_argument(
            "--force-upload",
            action="store_true",
            help="Force re-uploading images to Cloudinary even if the public_id already exists.",
        )
        parser.add_argument(
            "--skip-cloudinary",
            action="store_true",
            help="Skip Cloudinary API calls and resolve images to local/public HTTPS URLs or source URLs.",
        )

    def _discover_image_dirs(self, explicit_dir):
        base_dir = Path(settings.BASE_DIR)  # django_core
        candidates = []
        if explicit_dir:
            candidates.append(Path(explicit_dir))
        candidates.extend([
            base_dir / "media" / "seed_images",
            base_dir.parent.parent / "YetzoFrontend" / "public" / "images",
            Path("/var/www/YetzoFrontend/public/images"),
        ])
        return [p for p in candidates if p.exists() and p.is_dir()]

    def _configure_cloudinary(self):
        cfg = getattr(settings, "CLOUDINARY_STORAGE", {}) or {}
        cloud_name = cfg.get("CLOUD_NAME") or os.environ.get("CLOUDINARY_CLOUD_NAME", "")
        api_key = cfg.get("API_KEY") or os.environ.get("CLOUDINARY_API_KEY", "")
        api_secret = cfg.get("API_SECRET") or os.environ.get("CLOUDINARY_API_SECRET", "")
        if cloud_name and api_key and api_secret:
            cloudinary.config(
                cloud_name=cloud_name,
                api_key=api_key,
                api_secret=api_secret,
                secure=True,
            )
            return True
        return False

    def _find_local_file(self, slug, image_dirs, fallback_filename=""):
        exts = (".jpg", ".jpeg", ".png", ".webp")
        for directory in image_dirs:
            for ext in exts:
                candidate = directory / f"{slug}{ext}"
                if candidate.exists():
                    return candidate
        if fallback_filename:
            for directory in image_dirs:
                candidate = directory / fallback_filename
                if candidate.exists():
                    return candidate
        return None

    def _resolve_image_url(
        self,
        *,
        slug,
        folder,
        image_dirs,
        fallback_filename="",
        source_url="",
        cloudinary_enabled=False,
        force_upload=False,
        cache_map=None,
    ):
        public_id = f"{folder}/{slug}"
        if cache_map is not None and public_id in cache_map:
            return cache_map[public_id]

        local_file = self._find_local_file(slug, image_dirs, fallback_filename=fallback_filename)
        upload_source = str(local_file) if local_file else (source_url or "")

        if cloudinary_enabled and upload_source:
            if not force_upload:
                try:
                    existing = cloudinary.api.resource(public_id)
                    url = existing.get("secure_url") or existing.get("url")
                    if url:
                        if cache_map is not None:
                            cache_map[public_id] = url
                        return url
                except Exception:
                    pass
            try:
                uploaded = cloudinary.uploader.upload(
                    upload_source,
                    folder=folder,
                    public_id=slug,
                    overwrite=force_upload,
                    unique_filename=False,
                    resource_type="image",
                )
                url = uploaded.get("secure_url") or uploaded.get("url")
                if url:
                    self.stdout.write(f"  [Cloudinary] Uploaded {public_id} -> {url}")
                    if cache_map is not None:
                        cache_map[public_id] = url
                    return url
            except Exception as exc:
                self.stderr.write(f"  [Cloudinary WARN] Failed uploading {public_id}: {exc}")

        if local_file:
            media_catalog = Path(settings.MEDIA_ROOT or (Path(settings.BASE_DIR) / "media")) / "catalog"
            media_catalog.mkdir(parents=True, exist_ok=True)
            dest = media_catalog / f"{slug}{local_file.suffix}"
            if not dest.exists() or force_upload:
                shutil.copy2(local_file, dest)
            media_path = f"/{(settings.MEDIA_URL or '/media/').strip('/')}/catalog/{dest.name}"
            base = getattr(settings, "PUBLIC_BACKEND_URL", "https://sak.yetzo.com").rstrip("/")
            media_url = f"{base}{media_path}"
            if cache_map is not None:
                cache_map[public_id] = media_url
            return media_url

        return source_url or ""

    def _load_catalog_definitions(self):
        import seed_data
        import seed_new_categories

        combined = []
        for idx, item in enumerate(seed_data.CATALOG_DATA):
            cat_slug = slugify(item["category_name"])
            meta = CATEGORY_DEFAULTS.get(cat_slug, {})
            subcats = []
            for sc in item.get("subcategories", []):
                services = []
                for s in sc.get("services", []):
                    prices = s.get("price", {})
                    starting = min(prices.values()) if prices else 299
                    services.append({
                        "name": s["name"],
                        "slug": slugify(s["name"]),
                        "desc": s["desc"],
                        "starting_price": starting,
                        "duration": s.get("duration", 60),
                        "variants": s.get("variants", []),
                        "addons": s.get("addons", []),
                        "questions": s.get("questions", []),
                        "prices": prices,
                    })
                subcats.append({
                    "name": sc["name"],
                    "slug": slugify(f"{cat_slug}-{sc['name']}"),
                    "services": services,
                })
            combined.append({
                "category_name": item["category_name"],
                "slug": cat_slug,
                "icon_name": meta.get("icon_name", "home_repair_service"),
                "description": meta.get("description", f"Trusted {item['category_name']} professionals at your doorstep."),
                "local_image": meta.get("local_image", ""),
                "source_url": item.get("image_url", ""),
                "sort_order": idx + 1,
                "subcategories": subcats,
            })

        offset = len(combined)
        for idx, item in enumerate(seed_new_categories.NEW_CATEGORIES_DATA):
            combined.append({
                "category_name": item["category_name"],
                "slug": item.get("slug") or slugify(item["category_name"]),
                "icon_name": item.get("icon_name", "home_repair_service"),
                "description": item.get("description", ""),
                "local_image": "",
                "source_url": item.get("image_url", ""),
                "sort_order": offset + idx + 1,
                "subcategories": item.get("subcategories", []),
            })

        cat_by_slug = {c["slug"]: c for c in combined}
        for extra in EXTRA_CATALOG_ITEMS:
            cat_entry = cat_by_slug.get(extra["category_slug"])
            if not cat_entry:
                continue
            target_sc = next(
                (sc for sc in cat_entry["subcategories"] if sc["name"].lower() == extra["subcategory_name"].lower()),
                None,
            )
            if target_sc is None:
                target_sc = {
                    "name": extra["subcategory_name"],
                    "slug": slugify(f"{extra['category_slug']}-{extra['subcategory_name']}"),
                    "services": [],
                }
                cat_entry["subcategories"].append(target_sc)
            existing_names = {s["name"].strip().lower() for s in target_sc["services"]}
            if extra["service"]["name"].strip().lower() not in existing_names:
                target_sc["services"].append(extra["service"])

        return combined

    def handle(self, *args, **options):
        image_dirs = self._discover_image_dirs(options.get("images_dir", ""))
        cloudinary_enabled = False if options.get("skip_cloudinary") else self._configure_cloudinary()
        force_upload = bool(options.get("force_upload"))
        upload_cache = {}

        self.stdout.write(
            f"Image directories: {[str(p) for p in image_dirs]} | Cloudinary enabled: {cloudinary_enabled}"
        )

        # 1. Seed Cities & Zones
        cities = []
        city_map = {}
        for city_name, state_name in CITIES_TO_SEED:
            city, _ = City.objects.get_or_create(
                name=city_name,
                defaults={"state": state_name, "country": "India", "is_active": True},
            )
            if not city.is_active:
                city.is_active = True
                city.save(update_fields=["is_active"])
            for zone_name in DEFAULT_ZONES:
                Zone.objects.get_or_create(
                    city=city,
                    name=f"{city_name} {zone_name}",
                    defaults={"is_active": True},
                )
            cities.append(city)
            city_map[city.name] = city

        # 2. Seed Complete Catalog
        # Merge legacy duplicate 'ac-services' category into 'ac-service' if present
        ac_dup = Category.objects.filter(slug="ac-services").first()
        if ac_dup:
            ac_primary, _ = Category.objects.get_or_create(
                slug="ac-service",
                defaults={"name": "AC Service", "is_active": True, "sort_order": 1},
            )
            Subcategory.objects.filter(category=ac_dup).update(category=ac_primary)
            Service.objects.filter(category=ac_dup).update(category=ac_primary)
            ac_dup.delete()
            self.stdout.write("  [CLEANUP] Merged duplicate 'ac-services' category into 'ac-service'.")

        catalog = self._load_catalog_definitions()
        cat_count = subcat_count = service_count = rule_count = 0

        for cat_data in catalog:
            cat_img = self._resolve_image_url(
                slug=cat_data["slug"],
                folder="yetzo/categories",
                image_dirs=image_dirs,
                fallback_filename=cat_data.get("local_image", ""),
                source_url=cat_data.get("source_url", ""),
                cloudinary_enabled=cloudinary_enabled,
                force_upload=force_upload,
                cache_map=upload_cache,
            )

            cat, _ = Category.objects.update_or_create(
                slug=cat_data["slug"],
                defaults={
                    "name": cat_data["category_name"],
                    "icon_name": cat_data.get("icon_name", ""),
                    "description": cat_data.get("description", ""),
                    "image_url": cat_img or None,
                    "is_active": True,
                    "sort_order": cat_data.get("sort_order", 0),
                },
            )
            cat_count += 1

            for sc_data in cat_data["subcategories"]:
                sc_slug = sc_data.get("slug") or slugify(f"{cat.slug}-{sc_data['name']}")
                sc, _ = Subcategory.objects.update_or_create(
                    slug=sc_slug,
                    defaults={
                        "category": cat,
                        "name": sc_data["name"],
                        "is_active": True,
                    },
                )
                subcat_count += 1

                for s_data in sc_data["services"]:
                    s_slug = s_data.get("slug") or slugify(s_data["name"])
                    srv_img = self._resolve_image_url(
                        slug=s_slug,
                        folder="yetzo/services",
                        image_dirs=image_dirs,
                        fallback_filename=cat_data.get("local_image", ""),
                        source_url=cat_img or cat_data.get("source_url", ""),
                        cloudinary_enabled=cloudinary_enabled,
                        force_upload=force_upload,
                        cache_map=upload_cache,
                    )

                    srv = (
                        Service.objects.filter(slug=s_slug).first()
                        or (
                            Service.objects.filter(slug="outstation-relocation-transit-insurance").first()
                            if s_slug == "outstation-relocation"
                            else None
                        )
                        or Service.objects.filter(name__iexact=s_data["name"]).first()
                    )
                    defaults_payload = {
                        "category": cat,
                        "subcategory": sc,
                        "name": s_data["name"],
                        "slug": s_slug,
                        "description": s_data["desc"],
                        "image_url": srv_img or cat_img or None,
                        "starting_price": s_data["starting_price"],
                        "rating": 4.8,
                        "reviews_count": 128,
                        "status": "ACTIVE",
                        "supports_instant": True,
                        "supports_scheduled": True,
                        "estimated_duration_minutes": s_data.get("duration", 60),
                        "warranty_days": 30,
                        "seo_title": f"{s_data['name']} | Yetzo",
                        "seo_description": s_data["desc"],
                    }
                    if srv:
                        for k, v in defaults_payload.items():
                            setattr(srv, k, v)
                        srv.save()
                    else:
                        srv = Service.objects.create(**defaults_payload)
                    service_count += 1

                    for v_name in s_data.get("variants", []):
                        ServiceVariant.objects.get_or_create(
                            service=srv,
                            name=v_name,
                            defaults={"is_active": True},
                        )

                    for addon_tuple in s_data.get("addons", []):
                        a_name = addon_tuple[0]
                        a_price = addon_tuple[1] if len(addon_tuple) > 1 else 0
                        a_dur = addon_tuple[2] if len(addon_tuple) > 2 else 0
                        addon, _ = ServiceAddon.objects.update_or_create(
                            service=srv,
                            name=a_name,
                            defaults={"duration_minutes": a_dur, "is_active": True},
                        )
                        AddonPricing.objects.update_or_create(
                            addon=addon,
                            city=None,
                            defaults={"price": a_price},
                        )

                    for q_idx, q_tuple in enumerate(s_data.get("questions", [])):
                        q_text = q_tuple[0]
                        q_opts = q_tuple[1]
                        q, _ = ServiceQuestion.objects.get_or_create(
                            service=srv,
                            question_text=q_text,
                            defaults={"question_type": "RADIO", "is_required": True, "sort_order": q_idx},
                        )
                        for opt_val in q_opts:
                            ServiceQuestionOption.objects.get_or_create(
                                question=q,
                                label=opt_val,
                                defaults={"value": slugify(opt_val)},
                            )

                    # Global availability + pricing rule fallback
                    ServicePricingRule.objects.update_or_create(
                        service=srv,
                        city=None,
                        variant=None,
                        defaults={
                            "pricing_type": "FIXED",
                            "base_price": s_data["starting_price"],
                            "is_active": True,
                        },
                    )
                    rule_count += 1

                    prices = s_data.get("prices", {})
                    for city in cities:
                        ServiceAvailability.objects.update_or_create(
                            service=srv,
                            city=city,
                            zone=None,
                            defaults={"is_active": True},
                        )
                        city_price = prices.get(city.name, s_data["starting_price"])
                        ServicePricingRule.objects.update_or_create(
                            service=srv,
                            city=city,
                            variant=None,
                            defaults={
                                "pricing_type": "FIXED",
                                "base_price": city_price,
                                "is_active": True,
                            },
                        )
                        rule_count += 1

        # 3. Clear API list caches so new seed data serves immediately
        cache.delete_many([
            "yetzo_active_cities_v1_/api/v1/locations/cities/",
            "yetzo_active_categories_v1_/api/v1/categories/",
            "yetzo_active_categories_v1_/api/v1/services/categories/",
            "yetzo_active_categories_v2_/api/v1/categories/",
            "yetzo_active_categories_v2_/api/v1/services/categories/",
        ])

        self.stdout.write(
            self.style.SUCCESS(
                f"Seeded {len(cities)} cities, {cat_count} categories, {subcat_count} subcategories, "
                f"{service_count} ACTIVE services, and {rule_count} pricing rules."
            )
        )
