import os
import json
from datetime import datetime
from anthropic import Anthropic
from dotenv import load_dotenv
import urllib.request
import urllib.error

load_dotenv()

claude = Anthropic()

AIRTABLE_API_KEY = os.getenv("AIRTABLE_API_KEY")
AIRTABLE_BASE_ID = os.getenv("AIRTABLE_BASE_ID")
AIRTABLE_USERS_TABLE = "Users"
AIRTABLE_RECS_TABLE = "Recommendations"


# --- STEP 1: Airtable API helpers ---
def airtable_request(method, table, data=None, record_id=None):
    base_url = f"https://api.airtable.com/v0/{AIRTABLE_BASE_ID}/{table}"
    url = f"{base_url}/{record_id}" if record_id else base_url

    headers = {
        "Authorization": f"Bearer {AIRTABLE_API_KEY}",
        "Content-Type": "application/json"
    }

    body = json.dumps(data).encode("utf-8") if data else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)

    try:
        with urllib.request.urlopen(req) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        error_body = e.read().decode("utf-8")
        print(f"Airtable error: {e.code} - {error_body}")
        return None


def get_all_users():
    result = airtable_request("GET", AIRTABLE_USERS_TABLE)
    if result:
        return result.get("records", [])
    return []


def get_user_recommendations(user_record_id):
    result = airtable_request("GET", AIRTABLE_RECS_TABLE)
    if not result:
        return []
    recs = result.get("records", [])
    return [r for r in recs if user_record_id in r.get("fields", {}).get("User", [])]


def create_user(fields):
    data = {"fields": fields}
    return airtable_request("POST", AIRTABLE_USERS_TABLE, data)


def update_user(record_id, fields):
    data = {"fields": fields}
    return airtable_request("PATCH", AIRTABLE_USERS_TABLE, data, record_id)


def create_recommendation(fields):
    data = {"fields": fields}
    return airtable_request("POST", AIRTABLE_RECS_TABLE, data)


def update_recommendation_status(record_id, status):
    data = {"fields": {"Status": status}}
    return airtable_request("PATCH", AIRTABLE_RECS_TABLE, data, record_id)


# --- STEP 2: Format user data for Claude ---
def format_users_for_claude(users):
    if not users:
        return "No users in the system yet."

    formatted = ""
    for user in users:
        fields = user.get("fields", {})
        formatted += f"\nUser ID: {user['id']}\n"
        formatted += f"  Name: {fields.get('Name', 'Unknown')}\n"
        formatted += f"  Email: {fields.get('Email', 'N/A')}\n"
        formatted += f"  Location: {fields.get('Location', 'N/A')}\n"
        formatted += f"  Has Kids: {fields.get('Has Kids', False)}\n"
        formatted += f"  Kids Ages: {fields.get('Kids Ages', 'N/A')}\n"
        formatted += f"  Monthly Savings Goal: ${fields.get('Monthly Savings Goal', 0)}\n"
        formatted += f"  Onboarding Stage: {fields.get('Onboarding Stage', 'N/A')}\n"
        formatted += f"  Connected Bank: {fields.get('Connected Bank', False)}\n"
        formatted += f"  Notes: {fields.get('Notes', 'N/A')}\n"

    return formatted


# --- STEP 3: Generate proactive recommendations ---
def generate_recommendations(user):
    fields = user.get("fields", {})
    user_id = user["id"]

    context = f"""
User Profile:
- Name: {fields.get('Name')}
- Location: {fields.get('Location')}
- Has Kids: {fields.get('Has Kids', False)}
- Kids Ages: {fields.get('Kids Ages', 'N/A')}
- Monthly Savings Goal: ${fields.get('Monthly Savings Goal', 0)}
- Current Month: {datetime.now().strftime('%B %Y')}
"""

    response = claude.messages.create(
        model="claude-opus-4-5",
        max_tokens=1024,
        system="""You are a savings recommendation engine for a money-saving app.

Based on the user profile and current time of year, generate 3 specific, 
actionable savings recommendations.

Return a JSON array with this structure:
[
  {
    "type": "grocery|gas|activities|shopping|seasonal",
    "description": "specific actionable recommendation",
    "potential_savings": 25.00
  }
]

Be specific to their location and family situation.
Consider seasonal opportunities based on the current month.
Return only valid JSON, nothing else.""",
        messages=[{
            "role": "user",
            "content": f"Generate savings recommendations for this user:\n{context}"
        }]
    )

    try:
        text = response.content[0].text
        text = text.replace("```json", "").replace("```", "").strip()
        recommendations = json.loads(text)

        # Save recommendations to Airtable
        for rec in recommendations:
            create_recommendation({
                "User": user_id,
                "Type": rec["type"],
                "Description": rec["description"],
                "Potential Savings": rec["potential_savings"],
                "Status": "Sent",
                "Date Sent": datetime.now().strftime("%Y-%m-%d")
            })

        return recommendations
    except json.JSONDecodeError:
        return []


# --- STEP 4: Natural language CRM interface ---
def process_crm_command(command, users):
    users_text = format_users_for_claude(users)

    tools = [
        {
            "name": "create_user",
            "description": "Create a new user in the CRM",
            "input_schema": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "email": {"type": "string"},
                    "location": {"type": "string"},
                    "has_kids": {"type": "boolean"},
                    "kids_ages": {"type": "string"},
                    "monthly_savings_goal": {"type": "number"},
                    "onboarding_stage": {"type": "string"}
                },
                "required": ["name"]
            }
        },
        {
            "name": "generate_recommendations",
            "description": "Generate and save savings recommendations for a user",
            "input_schema": {
                "type": "object",
                "properties": {
                    "user_id": {
                        "type": "string",
                        "description": "The Airtable record ID of the user"
                    }
                },
                "required": ["user_id"]
            }
        }
    ]

    messages = [{
        "role": "user",
        "content": f"""Current CRM users:
{users_text}

Command: {command}"""
    }]

    system = """You are a CRM assistant for a money-saving app.
You help manage users and generate savings recommendations.
Use the available tools to fulfill the user's request.
Be concise and confirm what actions you took."""

    while True:
        response = claude.messages.create(
            model="claude-opus-4-5",
            max_tokens=1024,
            system=system,
            tools=tools,
            messages=messages
        )

        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason == "end_turn":
            for block in response.content:
                if hasattr(block, "text"):
                    return block.text
            return "Done."

        elif response.stop_reason == "tool_use":
            tool_results = []

            for block in response.content:
                if block.type == "tool_use":
                    result = ""

                    if block.name == "create_user":
                        inp = block.input
                        fields = {
                            "Name": inp.get("name"),
                            "Email": inp.get("email", ""),
                            "Location": inp.get("location", ""),
                            "Has Kids": inp.get("has_kids", False),
                            "Kids Ages": inp.get("kids_ages", ""),
                            "Monthly Savings Goal": inp.get("monthly_savings_goal", 0),
                            "Onboarding Stage": inp.get("onboarding_stage", "signup")
                        }
                        record = create_user(fields)
                        if record:
                            result = f"Created user {inp.get('name')} with ID {record['id']}"
                        else:
                            result = "Failed to create user"

                    elif block.name == "generate_recommendations":
                        user_id = block.input.get("user_id")
                        matching = [u for u in users if u["id"] == user_id]
                        if matching:
                            recs = generate_recommendations(matching[0])
                            result = f"Generated {len(recs)} recommendations"
                        else:
                            result = "User not found"

                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": result
                    })

            messages.append({"role": "user", "content": tool_results})


# --- STEP 5: Interactive session ---
def run_crm_agent():
    print("\n🤖 CRM Agent — Day 10")
    print("Managing your Savings App user database\n")

    print("Loading users from Airtable...")
    users = get_all_users()
    print(f"✅ Found {len(users)} users\n")

    print("Commands you can try:")
    print("  'Add a new user named Justin in Durango CO with 2 kids ages 8 and 10'")
    print("  'Generate recommendations for Justin'")
    print("  'Show me all users'")
    print("  'quit' to exit\n")

    while True:
        command = input("Command: ").strip()

        if command.lower() in ["quit", "exit", "q"]:
            print("Goodbye!")
            break

        if not command:
            continue

        # Refresh users before each command
        users = get_all_users()
        result = process_crm_command(command, users)

        print(f"\n✅ {result}\n")