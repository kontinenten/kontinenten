"""Kontinenten contributor applications and individual permissions.
Register inside backend/function_app.py at end with:
    from applications_api import register_applications
    register_applications(app, guarded, reply, APIError, validated_identity,
                          users_db, input_json, clean_email, now, TENANT)
Uses existing users Cosmos DB container to avoid additional provisioned RU/s.
"""
import re
import secrets
import hashlib
from datetime import datetime, timezone
from uuid import uuid4
from azure.cosmos import exceptions
from azure.core import MatchConditions

PERMISSIONS = frozenset({"view", "notes", "approve", "reject", "delete"})
APPLICATION_ROLES = {"Opinion writing", "Reporting and research", "Interviews", "Editing / fact-checking", "I'm open to anything"}


def register_applications(app, guarded, reply, APIError, validated_identity,
                          users_db, input_json, clean_email, now, TENANT):

    def require(req, permission):
        identity = validated_identity(req)
        account = users_db().read_item(identity["id"], partition_key=TENANT)
        if identity["role"] != "admin" and permission not in account.get("application_permissions", []):
            raise APIError(403, "You do not have permission to " + permission + " applications")
        return identity

    def safe_application(item):
        return {key: item.get(key) for key in (
            "id", "name", "email", "location", "role", "ideas", "status",
            "created_at", "updated_at", "decision_by", "decision_at", "notes")}

    def fetch_application(identifier):
        if not re.fullmatch(r"application:[0-9a-f-]{36}", identifier or ""):
            raise APIError(404, "Application not found")
        try:
            item = users_db().read_item(identifier, partition_key=TENANT)
        except exceptions.CosmosResourceNotFoundError:
            raise APIError(404, "Application not found") from None
        if item.get("type") != "application":
            raise APIError(404, "Application not found")
        return item

    def replace(item):
        try:
            return users_db().replace_item(
                item=item["id"], body=item,
                etag=item["_etag"], match_condition=MatchConditions.IfNotModified)
        except exceptions.CosmosHttpResponseError as error:
            if error.status_code == 412:
                raise APIError(409, "Someone changed this record. Refresh and retry") from None
            raise

    def audit(action, who, item_id):
        users_db().create_item({
            "id": "application-audit:" + str(uuid4()), "tenant": TENANT,
            "type": "application_audit", "action": action,
            "actor_id": who["id"], "application_id": item_id, "at": now()})

    # Public submission: accepts *only* narrowly validated fields; no authorization required.
    @app.route(route="applications", methods=["POST"])
    @guarded
    def submit_application(req):
        data = input_json(req, size=12000)
        if data.get("website", ""):  # Honeypot: silently discard automated form spam
            return reply({"ok": True}, 202)
        if data.get("consent") is not True:
            raise APIError(400, "Consent is required")
        name = data.get("name")
        location = data.get("location", "")
        role = data.get("role")
        ideas = data.get("ideas")
        if (not isinstance(name, str) or not 1 <= len(name.strip()) <= 100
                or not isinstance(location, str) or len(location) > 120
                or role not in APPLICATION_ROLES
                or not isinstance(ideas, str) or not 10 <= len(ideas.strip()) <= 2000):
            raise APIError(400, "Please check the application fields")
        email = clean_email(data.get("email"))
        # Per-email short cooldown. This is basic anti-spam, not a full network-wide limit.
        throttle_id = "application-cooldown:" + hashlib.sha256(email.encode()).hexdigest()
        container = users_db()
        try:
            previous = container.read_item(throttle_id, partition_key=TENANT)
            if previous.get("not_before", "") > now():
                raise APIError(429, "An application was recently submitted. Try again later")
        except exceptions.CosmosResourceNotFoundError:
            pass
        from datetime import timedelta
        cooldown = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        container.upsert_item({"id": throttle_id, "tenant": TENANT, "type": "application_cooldown", "not_before": cooldown})
        item = {"id": "application:" + str(uuid4()), "tenant": TENANT,
                "type": "application", "name": name.strip(), "email": email,
                "location": location.strip(), "role": role, "ideas": ideas.strip(),
                "status": "new", "notes": [], "created_at": now(),
