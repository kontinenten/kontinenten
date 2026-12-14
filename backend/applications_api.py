
"""Kontinenten contributor applications and individual permissions.

Uses the existing Cosmos DB users container.

In function_app.py, register with:

from applications_api import register_applications

register_applications(
    app, guarded, reply, APIError,
    validated_identity, users_db,
    input_json, clean_email, now, TENANT
)
"""

import re
import hashlib
from datetime import datetime, timezone, timedelta
from uuid import uuid4

from azure.cosmos import exceptions
from azure.core import MatchConditions


PERMISSIONS = frozenset({
    "view",
    "notes",
    "approve",
    "reject",
    "delete"
})

APPLICATION_ROLES = {
    "Opinion writing",
    "Reporting and research",
    "Interviews",
    "Editing / fact-checking",
    "I'm open to anything"
}


def register_applications(
    app,
    guarded,
    reply,
    APIError,
    validated_identity,
    users_db,
    input_json,
    clean_email,
    now,
    TENANT
):

    def require(req, permission):
        identity = validated_identity(req)

        account = users_db().read_item(
            item=identity["id"],
            partition_key=TENANT
        )

        if identity["role"] == "admin":
            return identity

        granted = account.get("application_permissions", [])

        if permission not in granted:
            raise APIError(
                403,
                "You do not have permission to " +
                permission + " applications"
            )

        return identity

    def safe_application(item):
        fields = (
            "id",
            "name",
            "email",
            "location",
            "role",
            "ideas",
            "status",
            "created_at",
            "updated_at",
            "decision_by",
            "decision_at",
            "notes"
        )

        return {
            key: item.get(key)
            for key in fields
        }

    def fetch_application(identifier):
        if not isinstance(identifier, str) or not re.fullmatch(
            r"application:[0-9a-f-]{36}",
            identifier
        ):
            raise APIError(404, "Application not found")

        try:
            item = users_db().read_item(
                item=identifier,
                partition_key=TENANT
            )
        except exceptions.CosmosResourceNotFoundError:
            raise APIError(
                404,
                "Application not found"
            ) from None

        if item.get("type") != "application":
            raise APIError(404, "Application not found")

        return item

    def replace(item):
        try:
            return users_db().replace_item(
                item=item["id"],
                body=item,
                etag=item["_etag"],
                match_condition=MatchConditions.IfNotModified
            )

        except exceptions.CosmosHttpResponseError as error:
            if error.status_code == 412:
                raise APIError(
                    409,
                    "Someone changed this record. Refresh and retry"
                ) from None
            raise

    def audit(action, who, item_id):
        users_db().create_item({
            "id": "application-audit:" + str(uuid4()),
            "tenant": TENANT,
            "type": "application_audit",
            "action": action,
            "actor_id": who["id"],
            "application_id": item_id,
            "at": now()
        })

    # --------------------------------------------------
    # PUBLIC APPLICATION SUBMISSION
    # --------------------------------------------------

    @app.route(
        route="applications",
        methods=["POST"]
    )
    @guarded
    def submit_application(req):

        data = input_json(req, size=12000)

        # Honeypot field for basic bot protection
        if data.get("website", ""):
            return reply({"ok": True}, 202)

        if data.get("consent") is not True:
            raise APIError(
                400,
                "Consent is required"
            )

        name = data.get("name")
        location = data.get("location", "")
        role = data.get("role")
        ideas = data.get("ideas")

        if (
            not isinstance(name, str)
            or not 1 <= len(name.strip()) <= 100
            or not isinstance(location, str)
            or len(location) > 120
            or not isinstance(role, str)
            or role not in APPLICATION_ROLES
            or not isinstance(ideas, str)
            or not 10 <= len(ideas.strip()) <= 2000
        ):
            raise APIError(
                400,
                "Please check the application fields"
            )

        email = clean_email(data.get("email"))

        container = users_db()

        # Basic five-minute cooldown per email address
        throttle_id = (
            "application-cooldown:" +
            hashlib.sha256(
                email.encode("utf-8")
            ).hexdigest()
        )

        try:
            previous = container.read_item(
                item=throttle_id,
                partition_key=TENANT
            )

            if previous.get("not_before", "") > now():
                raise APIError(
                    429,
                    "An application was recently submitted. "
                    "Try again later"
                )

        except exceptions.CosmosResourceNotFoundError:
            pass

        cooldown = (
            datetime.now(timezone.utc) +
            timedelta(minutes=5)
        ).isoformat().replace("+00:00", "Z")

        container.upsert_item({
            "id": throttle_id,
            "tenant": TENANT,
            "type": "application_cooldown",
            "not_before": cooldown
        })

        item = {
            "id": "application:" + str(uuid4()),
            "tenant": TENANT,
            "type": "application",
            "name": name.strip(),
            "email": email,
            "location": location.strip(),
            "role": role,
            "ideas": ideas.strip(),
            "status": "new",
            "notes": [],
            "created_at": now(),
            "updated_at": now(),
            "decision_at": None,
            "decision_by": None
        }

        container.create_item(item)

        return reply({
            "ok": True,
            "message": "Your application has been received"
        }, 201)

    # --------------------------------------------------
    # VIEW APPLICATIONS
    # --------------------------------------------------

    @app.route(
        route="editor/applications",
        methods=["GET"]
    )
    @guarded
    def list_applications(req):

        require(req, "view")

        results = list(users_db().query_items(
            query=(
                "SELECT * FROM c "
                "WHERE c.tenant=@t "
                "AND c.type='application'"
            ),
            parameters=[
                {"name": "@t", "value": TENANT}
            ],
            partition_key=TENANT
        ))

        results.sort(
            key=lambda item: item.get("created_at", ""),
            reverse=True
        )

        return reply({
            "applications": [
                safe_application(item)
                for item in results[:300]
            ]
        })

    # --------------------------------------------------
    # ADD INTERNAL NOTES
    # --------------------------------------------------

    @app.route(
        route="editor/applications/{application_id}/notes",
        methods=["POST"]
    )
    @guarded
    def add_note(req):

        who = require(req, "notes")

        data = input_json(req, size=3000)
        note = data.get("text")

        if (
            not isinstance(note, str)
            or not 1 <= len(note.strip()) <= 1500
        ):
            raise APIError(
                400,
                "Note must be 1–1500 characters"
            )

        item = fetch_application(
            req.route_params["application_id"]
        )

        notes = item.setdefault("notes", [])

        if len(notes) >= 100:
            raise APIError(
                400,
                "Note limit reached"
            )

        notes.append({
            "author_id": who["id"],
            "author_name": who["name"],
            "text": note.strip(),
            "at": now()
        })

        item["updated_at"] = now()

        item = replace(item)

        audit("note", who, item["id"])

        return reply({
            "application": safe_application(item)
        })

    # --------------------------------------------------
    # APPROVE OR REJECT APPLICATIONS
    # --------------------------------------------------

    @app.route(
        route="editor/applications/{application_id}/decision",
        methods=["POST"]
    )
    @guarded
    def decide(req):

        data = input_json(req, size=1000)
        decision = data.get("decision")

        if decision not in ("approved", "rejected"):
            raise APIError(
                400,
                "Decision must be approved or rejected"
            )

        required_permission = (
            "approve"
            if decision == "approved"
            else "reject"
        )

        who = require(req, required_permission)

        item = fetch_application(
            req.route_params["application_id"]
        )

        item.update({
            "status": decision,
            "updated_at": now(),
            "decision_at": now(),
            "decision_by": who["id"]
        })

        item = replace(item)

        audit(decision, who, item["id"])

        return reply({
            "application": safe_application(item)
        })

    # --------------------------------------------------
    # DELETE APPLICATIONS
    # --------------------------------------------------

    @app.route(
        route="editor/applications/{application_id}",
        methods=["DELETE"]
    )
    @guarded
    def delete_application(req):

        who = require(req, "delete")

        item = fetch_application(
            req.route_params["application_id"]
        )

        container = users_db()

        try:
            container.delete_item(
                item=item["id"],
                partition_key=TENANT,
                etag=item["_etag"],
                match_condition=MatchConditions.IfNotModified
            )

        except exceptions.CosmosHttpResponseError as error:
            if error.status_code == 412:
                raise APIError(
                    409,
                    "This application changed; refresh"
                ) from None
            raise

        audit("delete", who, item["id"])

        return reply({"ok": True})

    # --------------------------------------------------
    # CURRENT USER'S APPLICATION PERMISSIONS
    # --------------------------------------------------

    @app.route(
        route="editor/application-permissions",
        methods=["GET"]
    )
    @guarded
    def my_application_permissions(req):

        who = validated_identity(req)

        record = users_db().read_item(
            item=who["id"],
            partition_key=TENANT
        )

        is_admin = who["role"] == "admin"

        if is_admin:
            enabled = sorted(PERMISSIONS)
        else:
            enabled = sorted(
                PERMISSIONS.intersection(
                    record.get("application_permissions", [])
                )
            )

        return reply({
            "permissions": enabled,
            "is_admin": is_admin
        })

    # --------------------------------------------------
    # ADMINISTRATOR: VIEW TEAM PERMISSIONS
    # --------------------------------------------------

    @app.route(
        route="editor/application-team",
        methods=["GET"]
    )
    @guarded
    def application_team(req):

        who = validated_identity(req)

        if who["role"] != "admin":
            raise APIError(
                403,
                "Administrators only"
            )

        records = list(users_db().query_items(
            query=(
                "SELECT c.id,c.name,c.email,c.role,"
                "c.enabled,c.application_permissions "
                "FROM c "
                "WHERE c.tenant=@t AND c.type='user'"
            ),
            parameters=[
                {"name": "@t", "value": TENANT}
            ],
            partition_key=TENANT
        ))

        users = []

        for record in records:
            is_admin = record.get("role") == "admin"

            if is_admin:
                enabled = sorted(PERMISSIONS)
            else:
                enabled = sorted(
                    PERMISSIONS.intersection(
                        record.get("application_permissions", [])
                    )
                )

            users.append({
                "id": record["id"],
                "name": record.get("name"),
                "email": record.get("email"),
                "role": record.get("role"),
                "enabled": record.get("enabled", False),
                "permissions": enabled
            })

        return reply({"users": users})

    # --------------------------------------------------
    # ADMINISTRATOR: CHANGE INDIVIDUAL PERMISSIONS
    # --------------------------------------------------

    @app.route(
        route="editor/application-team/{account_id}/permissions",
        methods=["PUT"]
    )
    @guarded
    def update_application_permissions(req):

        who = validated_identity(req)

        if who["role"] != "admin":
            raise APIError(
                403,
                "Administrators only"
            )

        account_id = req.route_params["account_id"]

        if not re.fullmatch(
            r"user:[0-9a-f]{64}",
            account_id or ""
        ):
            raise APIError(
                404,
                "User not found"
            )

        data = input_json(req, size=2000)
        granted = data.get("permissions")

        if (
            not isinstance(granted, list)
            or len(granted) > len(PERMISSIONS)
            or any(
                not isinstance(permission, str)
                or permission not in PERMISSIONS
                for permission in granted
            )
            or len(set(granted)) != len(granted)
        ):
            raise APIError(
                400,
                "Invalid permissions"
            )

        if (
            any(p != "view" for p in granted)
            and "view" not in granted
        ):
            raise APIError(
                400,
                "View permission is required for "
                "other application permissions"
            )

        container = users_db()

        try:
            account = container.read_item(
                item=account_id,
                partition_key=TENANT
            )
        except exceptions.CosmosResourceNotFoundError:
            raise APIError(
                404,
                "User not found"
            ) from None

        if account.get("type") != "user":
            raise APIError(
                404,
                "User not found"
            )

        if account.get("role") == "admin":
            raise APIError(
                400,
                "Administrator access is always full"
            )

        account["application_permissions"] = sorted(granted)

        replace(account)

        audit(
            "permissions_changed",
            who,
            account_id
        )

        return reply({
            "ok": True,
            "permissions": sorted(granted)
        })
