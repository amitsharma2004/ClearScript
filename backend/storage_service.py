"""
Storage Service — AWS S3 adapter.
Saves completed session transcripts and translations.
"""

import json
import logging
import os
from datetime import datetime, timezone

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)


def save_session_to_s3(
    session_id: str,
    transcript: str,
    translation: str,
    target_language: str,
) -> str:
    """
    Persist the full session transcript and translation to S3.

    Args:
        session_id: Unique session identifier.
        transcript: Full original transcript text.
        translation: Full translated text.
        target_language: Language the transcript was translated to.

    Returns:
        S3 object key on success.

    Raises:
        RuntimeError: If the upload fails.
    """
    bucket = os.getenv("AWS_S3_BUCKET", "voice-transcripts")
    region = os.getenv("AWS_REGION", "us-east-1")

    payload = {
        "session_id": session_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "transcript": transcript,
        "translation": translation,
        "target_language": target_language,
    }

    now = datetime.now(timezone.utc)
    key = f"sessions/{now.strftime('%Y/%m/%d')}/{session_id}.json"

    try:
        s3 = boto3.client("s3", region_name=region)
        s3.put_object(
            Bucket=bucket,
            Key=key,
            Body=json.dumps(payload, ensure_ascii=False, indent=2),
            ContentType="application/json; charset=utf-8",
        )
        logger.info(f"Session {session_id} saved to s3://{bucket}/{key}")
        return key
    except (BotoCoreError, ClientError) as e:
        logger.error(f"S3 upload failed for session {session_id}: {e}")
        raise RuntimeError(f"S3 upload failed: {e}") from e
