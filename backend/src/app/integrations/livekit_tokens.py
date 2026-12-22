import json
from datetime import UTC, datetime, timedelta

from livekit import api

from app.core.config import get_settings


def mint_join_token(
    *, room_name: str, identity: str, display_name: str, session_id: str
) -> tuple[str, datetime]:
    """Room-scoped join token that also dispatches the sales agent into the room on creation.

    The user may publish only their microphone. Dispatch metadata carries the session id; the agent
    fetches everything else from the internal API, so nothing client-controlled is trusted.
    """
    s = get_settings()
    ttl = timedelta(minutes=s.livekit_token_ttl_minutes)
    token = (
        api.AccessToken(s.livekit_api_key, s.livekit_api_secret)
        .with_identity(identity)
        .with_name(display_name)
        .with_ttl(ttl)
        .with_grants(
            api.VideoGrants(
                room_join=True,
                room=room_name,
                can_publish=True,
                can_subscribe=True,
                can_publish_data=True,
                can_publish_sources=["microphone"],
            )
        )
        .with_room_config(
            api.RoomConfiguration(
                empty_timeout=60,
                departure_timeout=20,
                max_participants=2,
                agents=[
                    api.RoomAgentDispatch(
                        agent_name=s.agent_name, metadata=json.dumps({"session_id": session_id})
                    )
                ],
            )
        )
        .to_jwt()
    )
    return token, datetime.now(UTC) + ttl
