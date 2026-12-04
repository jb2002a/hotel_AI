from app.schemas.workflow_state import EmailAgentState, ExtractDataSchema
from app.services.llm_service import call_llm_structured


def email_extract(state: EmailAgentState) -> dict:
    """이메일 데이터(name, check_in, check_out) 추출 단계"""

    email_data = state["email_data"]

    extract_prompt = f"""
    Extract reservation fields from one hotel customer email.
    Return only the structured fields requested by the schema.

    [Email]
    Subject: {email_data["email_subject"]}
    Body: {email_data["email_content"]}

    [Fields to extract]
    - name: the customer's full name, only if the customer states it in the email. If not found, use null.
    - check_in: check-in date in YYYY-MM-DD format, only if the date is clearly stated or directly inferable. If not found, use null.
    - check_out: check-out date in YYYY-MM-DD format, only if the date is clearly stated or directly inferable. If not found, use null.

    [Rules]
    1. Do not guess missing values.
    2. Do not use the sender email address as the customer's name.
    3. If the email mentions only one date, fill only the matching field and set the other date to null.
    4. Keep all unknown fields as null.
    """
    extract_data = call_llm_structured(extract_prompt, ExtractDataSchema).model_dump()

    return {"extract_data": extract_data}
