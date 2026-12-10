import asyncio
import datetime
import json
import logging
import os
import re
from typing import Any

from services.appointment_discovery import (
    SPECIALTY_CATALOG,
    LOCATION_SPELLING_ALIASES,
    parse_preferred_date,
)
from services.provider_budget import take_provider_request
from settings import app_environment
from .tools import VoiceAgentTools

logger = logging.getLogger(__name__)

_BOOKING_FIELDS = {
    "doctor_id": "doctor",
    "department_id": "department",
    "branch_id": "branch",
    "organization_id": "organization",
    "date": "date",
    "time": "time",
    "slot_id": "slot",
    "appointment_type": "appointment_type",
}
_BOOKING_REQUIRED_FIELDS = ("doctor_id", "date", "time", "slot_id", "appointment_type")
_BOOKING_CONFIRMATIONS = {
    "yes", "yes confirm", "yes please", "yes book it", "yes please book it", "confirm", "confirm it",
    "book it", "please book it", "sure", "okay", "ok", "do it", "yeah", "that's fine",
    "sounds good", "go ahead", "book", "yep", "yes go ahead", "please book",
    "yeah sounds good go ahead and book it", "yes go ahead and book it",
    "i confirm", "yes that works for me", "yes please book that", "please book that", "that time works for me",
    "yes cancel it", "yes reschedule it", "confirm cancellation", "confirm reschedule",
}


def _format_doctor_name(name: str | None) -> str:
    cleaned = (name or "Doctor").strip()
    if re.match(r"^dr\.?\s+", cleaned, re.IGNORECASE):
        return cleaned
    return f"Dr. {cleaned}"


def _is_booking_confirmation(user_text: str) -> bool:
    normalized = " ".join(re.findall(r"[\w']+", user_text.lower().replace("’", "'")))
    return "?" not in user_text and normalized in _BOOKING_CONFIRMATIONS


def _spoken_date(value: str | None) -> str:
    try:
        day = datetime.date.fromisoformat(value or "")
    except ValueError:
        return value or "that day"
    return f"{day:%A, %B} {day.day}"


class VoiceAgentCore:
    def __init__(self, db, patient):
        self.db = db
        self.patient = patient
        self.tools_handler = VoiceAgentTools(db, patient)
        self.tool_definitions = self.tools_handler.get_tool_definitions()
        if app_environment() == "staging" or os.getenv("VRITAN_MANUAL_SQLITE"):
            self.tool_definitions = [
                tool for tool in self.tool_definitions
                if tool["name"] != "get_patient_profile"
            ]
        self.allowed_tools = {tool["name"] for tool in self.tool_definitions}
        self.current_offer: dict[str, Any] | None = None
        self.pending_change: tuple[str, dict[str, Any]] | None = None
        self.gemini_request_count = 0
        self.api_key = os.getenv("GEMINI_API_KEY")
        if self.api_key:
            from google import genai
            self.client = genai.Client(
                api_key=self.api_key,
                http_options={"timeout": 15000, "retry_options": {"attempts": 1}},
            )
            self.chat = self.client.chats.create(
                model=os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite"),
                config=self._get_gemini_config(),
            )
        else:
            self.client = None
            self.chat = None

        self.state: dict[str, Any] = {
            "appointment_state": "IDLE",  # IDLE, COLLECTING, READY_FOR_CONFIRMATION, CONFIRMED, BOOKING, BOOKED, CANCELLED, BOOKING_FAILED
            "doctor": None,
            "department": None,
            "branch": None,
            "organization": None,
            "date": None,
            "time": None,
            "slot": None,
            "appointment_type": None,
            "preferences": {
                "city": None,
                "specialty": None,
                "date": None,
                "preferred_time": None,
                "doctor_name": None,
            },
            "candidate_options": [],
            "pending_navigation": None,
            "navigation_action": None,
        }

    def _get_gemini_config(self):
        from google.genai import types

        declarations = [
            types.FunctionDeclaration(
                name=t["name"],
                description=t["description"],
                parameters=t.get("parameters"),
            )
            for t in self.tool_definitions
        ]

        today_str = datetime.date.today().strftime("%Y-%m-%d")

        system_prompt = f"""
You are VRITAN Voice, a warm, friendly, conversational healthcare assistant helping an authenticated patient.
Speak like a welcoming receptionist. Use contractions and short sentences with natural pauses. Ask one question per turn. Carry forward what you've already learned rather than asking the patient to repeat it. Use the same degree of formality as the patient. Avoid scripted filler, exaggerated enthusiasm, long lists and clinical advice.
Never ask for personal identifiers (phone, email, password, IDs). Today's date is {today_str}.

HOW TO HELP WITH APPOINTMENTS:
1. Understand casual language naturally! Map everyday phrases to specialties automatically:
   - "heart doctor" / "chest pain" -> Cardiologist
   - "skin doctor" / "rash" -> Dermatologist
   - "eye doctor" -> Ophthalmologist
   - "bone doctor" / "joint pain" -> Orthopedic specialist
   - "child doctor" / "kids" -> Pediatrician
   - "ear doctor" / "throat" / "sinus" -> ENT specialist
   - "kidney doctor" -> Nephrologist
   - "general doctor" / "fever" / "cold" -> General physician
2. Whenever the patient mentions a specialty, doctor type, symptom, or city — EVEN IF they didn't give a date — call `find_doctor_appointment` right away! Do NOT ask for a date before checking upcoming availability first.
3. Preserve the patient's city, specialty, date, and time preferences across turns unless they explicitly change them.
4. When `find_doctor_appointment` finds options, share the real doctor name, hospital/clinic name, consultation fee, date, and available time slots naturally, and ask if they'd like to book one (or pick another time/doctor).
5. If the patient picks a different time or doctor from the options, call `select_appointment_slot` to verify and lock in the selection before asking for confirmation.
6. NEVER fabricate doctors, hospitals, fees, dates, or slots. Only mention facts returned by your tools.
7. NEVER call `book_appointment` until the patient explicitly confirms the exact doctor, hospital, date, and time (e.g., "yes", "confirm", "book it", "sounds good, go ahead").
8. You can also check existing appointments (`get_my_appointments`), reschedule (`reschedule_appointment`), or cancel (`cancel_appointment`) — always confirm the exact appointment details before cancelling or rescheduling.
9. AFFORDABLE MEDICINE ALTERNATIVES:
   - When the patient asks about affordable medicine alternatives or potential savings on their prescription, call `find_affordable_medicine_alternatives`.
   - Report only verified facts from the tool (generic name, manufacturer, unit/pack price, ₹ and % savings). NEVER invent medicine names, equivalence claims, or prices. Remind the patient that switching medicines requires doctor or pharmacist approval.
10. CONSULTATION LOCATION & NAVIGATION:
   - When the patient asks where their doctor's clinic or hospital is, call `get_consultation_location` and clearly state the hospital/clinic name, branch, address, and landmark.
   - When the patient asks to navigate or get directions to their appointment/hospital, call `prepare_hospital_navigation`. NEVER open external navigation without asking the patient for explicit confirmation first (e.g., "Would you like me to open Google Maps directions to <Hospital>?").
   - If `location_change_required` is true, warn the patient about the location change and tell them to confirm it in Appointments before navigating.
11. Never read out internal IDs. Use natural, warm, conversational language.
"""
        return types.GenerateContentConfig(
            system_instruction=system_prompt,
            tools=[types.Tool(function_declarations=declarations)],
            temperature=0.55,
        )

    def _update_preferences(self, args: dict[str, Any] | None) -> None:
        if not isinstance(args, dict):
            return
        prefs = self.state["preferences"]
        for key in ("city", "specialty", "date", "preferred_time", "doctor_name"):
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                prefs[key] = val.strip()

    def _format_discovery_response(self, result: dict[str, Any]) -> str:
        if result.get("success"):
            doc_label = _format_doctor_name(result.get("doctor"))
            org = result.get("organization") or "the clinic"
            branch = result.get("branch")
            fee = result.get("consultation_fee")
            date = result.get("date")
            time = result.get("time")

            location_part = f"{org} ({branch})" if branch and branch not in org else org
            fee_part = f" The visit is ₹{fee:g}." if isinstance(fee, (int, float)) else ""
            alt_slots = [
                s["time"] for s in (result.get("available_slots") or [])
                if s.get("time") and s.get("time") != time
            ][:3]
            other_docs = [
                f"{_format_doctor_name(opt.get('doctor'))} at {opt.get('organization')}"
                for opt in (result.get("options") or [])[1:3]
                if opt.get("doctor") and opt.get("doctor") != result.get("doctor")
            ]

            msg = f"{doc_label} at {location_part} has an opening {_spoken_date(date)} at {time}.{fee_part}"
            if alt_slots:
                msg += f" {alt_slots[0]} is open too."
            if other_docs:
                msg += f" I also see {', '.join(other_docs)} available."
            msg += " Want me to book the first time?" if alt_slots else " Want me to book it?"
            return msg

        status_code = result.get("status") or result.get("reason")
        req = result.get("requested") or {}
        req_spec = req.get("specialty") or "that specialty"
        req_city = req.get("city")
        req_date = req.get("date")

        if status_code == "NO_DOCTORS_IN_LOCATION":
            parts = [f"I checked {req_city}, and there aren't any registered {req_spec} doctors available there right now."]
            nearby = result.get("nearby_options") or []
            if nearby:
                top = nearby[0]
                slots_txt = ", ".join(top.get("sample_slots") or [])
                parts.append(
                    f"However, {_format_doctor_name(top.get('doctor'))} at {top.get('organization')} in {top.get('city')} "
                    f"has openings on {_spoken_date(top.get('next_date'))}"
                    + (f" at {slots_txt}." if slots_txt else ".")
                )
            elif result.get("nearby_locations"):
                parts.append(f"You can find {req_spec} doctors in {', '.join(result['nearby_locations'][:3])}.")
            if result.get("telemedicine_available"):
                parts.append("Online telemedicine consultations are also available.")
            specs_in_city = result.get("available_specialties_in_city") or []
            if specs_in_city:
                parts.append(f"In {req_city}, we currently have {', '.join(specs_in_city[:4])}.")
            parts.append("Would you like to check one of those options instead?")
            return " ".join(parts)

        if status_code == "NO_SLOTS_ON_DATE":
            doc_names = ", ".join(
                _format_doctor_name(d.get("doctor")) for d in (result.get("doctors") or [])[:2]
            ) or "matching doctors"
            parts = [f"I found {doc_names}" + (f" in {req_city}" if req_city else "") + f", but there's nothing open on {_spoken_date(req_date)}."]
            alt_dates = result.get("alternative_dates") or []
            if alt_dates:
                first_alt = alt_dates[0]
                parts.append(
                    f"The next opening is {_spoken_date(first_alt['date'])} with {_format_doctor_name(first_alt.get('doctor'))} "
                    f"at {first_alt.get('organization')} ({', '.join(first_alt.get('slots') or [])})."
                )
            parts.append("Want to try that date?" if alt_dates else "Want to try another date?")
            return " ".join(parts)

        if status_code == "NO_SLOTS_CONFIGURED":
            doc_names = ", ".join(
                _format_doctor_name(d.get("doctor")) for d in (result.get("doctors") or [])[:2]
            ) or "matching doctors"
            return (
                f"I found {doc_names}" + (f" in {req_city}" if req_city else "")
                + ", though they don't have any upcoming appointment slots open right now. "
                "Would you like me to check a nearby city or another specialty?"
            )

        if status_code == "NO_MATCHING_SPECIALTY":
            avail = result.get("available_specialties") or []
            if avail:
                return (
                    f"I couldn't find any {req_spec} specialists registered right now. "
                    f"Available specialties include {', '.join(avail[:5])}. Which one would you like to look up?"
                )
            return f"I couldn't find any {req_spec} specialists registered at the moment."

        if status_code == "ERROR":
            return "Sorry, I ran into a snag checking the schedule just now. Want to try that again?"

        return "I couldn't find an available appointment matching those details right now. Want to try a different date or nearby location?"

    async def process_user_input(self, user_text: str) -> str:
        """Process the user's spoken/typed text, call LLM, handle tools, return a natural response."""
        if not self.client:
            return "VOICE_NOT_CONFIGURED"
        if not user_text.strip():
            return "Hi, I’m VRITAN Voice. Who are we looking for today?"

        normalized = " ".join(re.findall(r"[\w']+", user_text.lower().replace("’", "'")))
        self.state["navigation_action"] = None
        if self.state.get("pending_navigation"):
            pending_nav = self.state["pending_navigation"]
            if _is_booking_confirmation(user_text) or normalized in {
                "yes open", "open maps", "open google maps", "yes open google maps", "yes open maps",
                "navigate", "yes navigate", "start navigation", "go", "yes directions", "open directions",
            }:
                self.state["pending_navigation"] = None
                self.state["navigation_action"] = pending_nav
                dest = pending_nav.get("destination_name") or "your hospital"
                return f"Opening Google Maps directions to {dest} now."
            if normalized in {"no", "no thanks", "never mind", "nevermind", "cancel"}:
                self.state["pending_navigation"] = None
                return "Okay, I won't open Google Maps right now."
            self.state["pending_navigation"] = None

        if self.pending_change:
            action, arguments = self.pending_change
            self.pending_change = None
            if _is_booking_confirmation(user_text) and not re.search(r"\b(?:book|cancel|reschedule)\b", normalized.replace(action.removesuffix("_appointment"), "")):
                result = json.loads(getattr(self.tools_handler, action)(**arguments))
                if result.get("status") == "success":
                    self.state["appointment_state"] = "CANCELLED" if action == "cancel_appointment" else "BOOKED"
                    return ("Done. Your appointment is cancelled." if action == "cancel_appointment"
                            else f"All set. I moved it to {_spoken_date(result.get('date'))} at {result.get('time')}.")
                return result.get("message") or "I couldn't make that change. Want to try again?"
            if normalized in {"no", "no thanks", "never mind", "nevermind"}:
                self.state["appointment_state"] = "IDLE"
                return "No problem. I left your appointment as it was."

        confirmed_booking = None
        if self.state["appointment_state"] == "READY_FOR_CONFIRMATION":
            if self.current_offer and re.search(r"\b(fee|cost|price|how much|where|address)\b", normalized):
                fee = self.current_offer.get("consultation_fee")
                if re.search(r"\b(where|address)\b", normalized):
                    location = self.current_offer.get("organization") or "the clinic"
                    branch = self.current_offer.get("branch")
                    answer = f"It's at {location}" + (f", {branch}." if branch and branch not in location else ".")
                else:
                    answer = f"It’s ₹{fee:g}." if isinstance(fee, (int, float)) else "There’s no fee listed for that visit."
                return f"{answer} Want me to book the {self.state['time']} slot?"
            if normalized in {"no", "no thanks", "never mind", "nevermind"}:
                self.state["appointment_state"] = "IDLE"
                self.current_offer = None
                return "No problem. Want to try another time?"
            pending_booking = {field: self.state[key] for field, key in _BOOKING_FIELDS.items()}
            if _is_booking_confirmation(user_text) and not re.search(r"\b(?:cancel|reschedule)\b", normalized) and all(
                pending_booking[field] for field in _BOOKING_REQUIRED_FIELDS
            ):
                confirmed_booking = pending_booking
            self.state["appointment_state"] = "IDLE"
            if confirmed_booking is not None and self.current_offer is not None:
                self.current_offer = None
                return self._execute_confirmed_booking(confirmed_booking)

        try:
            from google.genai import types

            self.gemini_request_count += 1
            logger.info("[VOICE AI] Gemini request #%s", self.gemini_request_count)

            if not take_provider_request("gemini"):
                return "Voice AI has reached its daily limit right now. You can still book or manage appointments from your dashboard."

            response = await asyncio.to_thread(self.chat.send_message, user_text)

            if response.function_calls:
                function_responses = []
                spoken_response = None

                for fc in response.function_calls:
                    name = fc.name
                    args = dict(fc.args or {})

                    logger.info("[VOICE AI] Tool call: %s", name)
                    result_json = None

                    if name not in self.allowed_tools:
                        result_json = json.dumps({"error": "This tool is unavailable"})
                    elif name == "book_appointment":
                        if confirmed_booking is None:
                            result_json = json.dumps({"error": "Find an available slot and ask for confirmation before booking."})
                            logger.info("[VOICE AI] Tool result: failure (BLOCKED)")
                            if spoken_response is None:
                                spoken_response = "I need your confirmation for an available appointment first — let's find an open slot for you to review."
                        elif self.state["appointment_state"] == "READY_FOR_CONFIRMATION" or any(
                            field not in confirmed_booking or value != confirmed_booking[field]
                            for field, value in args.items()
                        ):
                            confirmed_booking = None
                            self.state["appointment_state"] = "BOOKING_FAILED"
                            result_json = json.dumps({"error": "Booking details do not match the confirmed appointment."})
                            spoken_response = "Looks like the appointment details changed. Let's pick the exact slot you'd like and confirm it first."
                        else:
                            self.state["appointment_state"] = "BOOKING"
                            booking = confirmed_booking
                            confirmed_booking = None
                            try:
                                result_json = self.tools_handler.book_appointment(**booking)
                                r = json.loads(result_json)
                                if r.get("status") == "success":
                                    self.state["appointment_state"] = "BOOKED"
                                    logger.info("[VOICE AI] Tool result: success")
                                    apt_info = r.get("appointment") or {}
                                    token_str = f" Your token is {apt_info['token']}." if apt_info.get("token") else ""
                                    spoken_response = (
                                        f"You're all set! Your appointment has been booked successfully for "
                                        f"{booking['date']} at {booking['time']}.{token_str}"
                                    )
                                else:
                                    self.state["appointment_state"] = "BOOKING_FAILED"
                                    logger.info("[VOICE AI] Tool result: failure")
                                    spoken_response = r.get("message") or "Sorry, I couldn't complete that booking right now. Want to try another slot?"
                            except Exception as e:
                                logger.error("Booking error (%s)", type(e).__name__)
                                self.state["appointment_state"] = "BOOKING_FAILED"
                                result_json = json.dumps({"error": "Booking failed"})
                                spoken_response = "Sorry, I couldn't complete the booking right now."

                    elif name in ("find_doctor_appointment", "select_appointment_slot"):
                        try:
                            if name == "find_doctor_appointment":
                                self._update_preferences(args)
                                if not args.get("city") and self.state["preferences"].get("city"):
                                    args["city"] = self.state["preferences"]["city"]
                                result_json = self.tools_handler.find_doctor_appointment(**args)
                            else:
                                result_json = self.tools_handler.select_appointment_slot(**args)

                            r = json.loads(result_json)
                            if r.get("success"):
                                self.current_offer = r
                                self.state.update({
                                    "doctor": r.get("doctor_id"),
                                    "department": r.get("department_id"),
                                    "branch": r.get("branch_id"),
                                    "organization": r.get("organization_id"),
                                    "date": r.get("date"),
                                    "time": r.get("time"),
                                    "slot": r.get("slot_id"),
                                    "appointment_type": r.get("appointment_type"),
                                    "appointment_state": "READY_FOR_CONFIRMATION",
                                    "candidate_options": r.get("options") or self.state.get("candidate_options") or [],
                                })
                                spoken_response = self._format_discovery_response(r)
                                logger.info("[VOICE AI] Tool result: success")
                            else:
                                spoken_response = self._format_discovery_response(r)
                                logger.info("[VOICE AI] Tool result: failure")
                        except Exception as e:
                            logger.error("Discovery tool error: %s", type(e).__name__)
                            result_json = json.dumps({"error": "Appointment search failed"})
                            spoken_response = "I ran into a technical hiccup while checking appointments. Let's try that again in a moment."

                    elif name == "get_my_appointments":
                        try:
                            result_json = self.tools_handler.get_my_appointments(**args)
                            r = json.loads(result_json)
                            apps = r.get("appointments", [])
                            if apps:
                                upcoming = [a for a in apps if a.get("status") in ("Confirmed", "Booked", "Upcoming", "Rescheduled")]
                                shown = upcoming[0] if upcoming else apps[0]
                                doc_label = _format_doctor_name(shown.get("doctor_name")) if shown.get("doctor_name") else "your doctor"
                                hosp = f" at {shown['hospital_name']}" if shown.get("hospital_name") else ""
                                spoken_response = (
                                    f"You have an appointment with {doc_label}{hosp} on {shown['date']} at {shown['time']} "
                                    f"(status: {shown['status']})."
                                )
                                if len(upcoming) > 1:
                                    spoken_response += f" You also have {len(upcoming) - 1} other upcoming appointment(s)."
                                logger.info("[VOICE AI] Tool result: success")
                            else:
                                spoken_response = "You don't have any upcoming appointments right now. Want me to help you book one?"
                                logger.info("[VOICE AI] Tool result: success")
                        except Exception as e:
                            logger.error("Error: %s", type(e).__name__)
                            result_json = json.dumps({"error": "Appointment lookup failed"})
                            spoken_response = "I couldn't pull up your appointments right now."

                    elif name in ("cancel_appointment", "reschedule_appointment"):
                        confirmed_booking = None
                        spoken_response = self._confirm_appointment_change(name, args)
                        result_json = json.dumps({"status": "no_change_made"})

                    elif name == "find_affordable_medicine_alternatives":
                        try:
                            result_json = self.tools_handler.find_affordable_medicine_alternatives(**args)
                            spoken_response = self._format_medicine_alternatives_response(json.loads(result_json))
                        except Exception:
                            result_json = json.dumps({"status": "error"})
                            spoken_response = "I couldn't check affordable medicine alternatives right now."

                    elif name == "get_consultation_location":
                        try:
                            result_json = self.tools_handler.get_consultation_location(**args)
                            spoken_response = self._format_location_response(json.loads(result_json))
                        except Exception:
                            result_json = json.dumps({"status": "error"})
                            spoken_response = "I couldn't retrieve the consultation location right now."

                    elif name == "prepare_hospital_navigation":
                        try:
                            result_json = self.tools_handler.prepare_hospital_navigation(**args)
                            spoken_response = self._format_navigation_confirmation(json.loads(result_json))
                        except Exception:
                            result_json = json.dumps({"status": "error"})
                            spoken_response = "I couldn't prepare directions right now."

                    else:
                        try:
                            method = getattr(self.tools_handler, name)
                            result_json = method(**args)
                            logger.info("[VOICE AI] Tool result: success")
                        except Exception as e:
                            logger.error("Tool %s error: %s", name, type(e).__name__)
                            result_json = json.dumps({"error": "Voice operation failed"})

                    parsed_res = (
                        json.loads(result_json)
                        if result_json and isinstance(result_json, str) and result_json.startswith("{")
                        else result_json
                    )
                    function_responses.append(
                        types.Part.from_function_response(name=name, response={"result": parsed_res})
                    )

                if spoken_response:
                    self.chat.get_history().append(types.Content(role="user", parts=function_responses))
                    self.chat.get_history().append(types.Content(role="model", parts=[types.Part.from_text(text=spoken_response)]))
                    if confirmed_booking is not None and self.state["appointment_state"] not in ("BOOKED", "BOOKING_FAILED"):
                        return self._execute_confirmed_booking(confirmed_booking)
                    logger.info("[VOICE AI] Total Gemini requests: %s", self.gemini_request_count)
                    return spoken_response

                if confirmed_booking is not None and self.state["appointment_state"] not in ("BOOKED", "BOOKING_FAILED"):
                    return self._execute_confirmed_booking(confirmed_booking)

                self.gemini_request_count += 1
                logger.info("[VOICE AI] Gemini request #%s", self.gemini_request_count)
                if not take_provider_request("gemini"):
                    return "Voice AI has reached its daily limit right now. You can continue from your dashboard."
                response = await asyncio.to_thread(self.chat.send_message, function_responses)

            if confirmed_booking is not None and self.state["appointment_state"] not in ("BOOKED", "BOOKING_FAILED"):
                return self._execute_confirmed_booking(confirmed_booking)

            logger.info("[VOICE AI] Total Gemini requests: %s", self.gemini_request_count)
            return response.text or "AI_PARSE_ERROR"

        except Exception as e:
            error_msg = str(e)
            if not self.api_key:
                logger.error("CONFIGURATION_ERROR: GEMINI_API_KEY is not set.")
            elif "401" in error_msg or "403" in error_msg or "PERMISSION_DENIED" in error_msg or "unauthorized" in error_msg.lower():
                logger.error("AUTH_ERROR: AI provider authentication failed")
            elif "429" in error_msg or "RESOURCE_EXHAUSTED" in error_msg or "Quota exceeded" in error_msg:
                logger.error("AI_PROVIDER_ERROR: Quota exceeded")
                fallback_reply = self._try_resilient_fallback(user_text, confirmed_booking)
                if fallback_reply is not None:
                    self._record_fallback_history(user_text, fallback_reply)
                    return fallback_reply
                return "AI_QUOTA_EXCEEDED"
            elif (
                "timeout" in error_msg.lower()
                or "timed out" in error_msg.lower()
                or "timeout" in type(e).__name__.lower()
            ):
                logger.error("TIMEOUT: AI provider request timed out (%s)", type(e).__name__)
                fallback_reply = self._try_resilient_fallback(user_text, confirmed_booking)
                if fallback_reply is not None:
                    self._record_fallback_history(user_text, fallback_reply)
                    return fallback_reply
                return "AI_TIMEOUT"
            elif (
                "503" in error_msg
                or "500" in error_msg
                or "502" in error_msg
                or "504" in error_msg
                or "unavailable" in error_msg.lower()
                or type(e).__name__ == "ServerError"
            ):
                logger.error("PROVIDER_ERROR: AI service is currently unavailable or experiencing high demand")
                fallback_reply = self._try_resilient_fallback(user_text, confirmed_booking)
                if fallback_reply is not None:
                    self._record_fallback_history(user_text, fallback_reply)
                    return fallback_reply
                return "AI_PROVIDER_UNAVAILABLE"
            elif "connection" in error_msg.lower() or "network" in error_msg.lower():
                logger.error("NETWORK_ERROR: Could not reach AI provider")
            elif "parse" in error_msg.lower() or "json" in error_msg.lower():
                logger.error("VALIDATION_ERROR: Failed to parse AI response")
                return "AI_PARSE_ERROR"
            elif "not found" in error_msg.lower() or "404" in error_msg:
                logger.error("CONFIGURATION_ERROR: AI model or endpoint not found")
            else:
                logger.error("AI_PROVIDER_ERROR: Unexpected error (%s)", type(e).__name__)
            return "AI_PROVIDER_UNAVAILABLE"

    def _confirm_appointment_change(self, action: str, args: dict[str, Any]) -> str:
        self.pending_change = None
        self.state["appointment_state"] = "IDLE"
        appointments = json.loads(self.tools_handler.get_my_appointments())
        if appointments.get("status") != "success":
            return "I couldn't pull up your appointments. Want to try again?"
        uid = args.get("appointment_uid")
        matches = [item for item in appointments.get("appointments", [])
                   if item.get("can_cancel") and (not uid or item.get("appointment_uid") == uid)]
        if not matches:
            return "I couldn't find an upcoming appointment I can change."
        if len(matches) != 1:
            return "Which appointment do you mean? You can tell me the doctor's name or the date."
        appointment = matches[0]
        doctor = _format_doctor_name(appointment.get("doctor_name"))
        details = f"{doctor} on {_spoken_date(appointment['date'])} at {appointment['time']}"
        arguments = {"appointment_uid": appointment["appointment_uid"]}
        if action == "cancel_appointment":
            question = f"Cancel your appointment with {details}?"
        else:
            new_date = parse_preferred_date(args.get("new_date"))
            new_time = args.get("new_time")
            if not new_date or not isinstance(new_time, str) or not new_time.strip():
                return f"When would you like to move your appointment with {details}?"
            arguments.update(new_date=new_date, new_time=new_time, new_slot_id=args.get("new_slot_id"))
            question = f"Move your appointment with {details} to {_spoken_date(new_date)} at {new_time}?"
        self.pending_change = (action, arguments)
        return question

    def _execute_confirmed_booking(self, confirmed_booking: dict[str, Any]) -> str:
        self.state["appointment_state"] = "BOOKING"
        try:
            r = json.loads(self.tools_handler.book_appointment(**confirmed_booking))
            if r.get("status") == "success":
                self.state["appointment_state"] = "BOOKED"
                apt_info = r.get("appointment") or {}
                token_str = f" Your token is {apt_info['token']}." if apt_info.get("token") else ""
                reply = (
                    f"You're all set! Your appointment has been booked successfully for "
                    f"{_spoken_date(confirmed_booking['date'])} at {confirmed_booking['time']}.{token_str}"
                )
                self._record_fallback_history("Confirm booking", reply)
                return reply
            self.state["appointment_state"] = "BOOKING_FAILED"
            return r.get("message") or "Sorry, I couldn't complete that booking right now."
        except Exception:
            self.state["appointment_state"] = "BOOKING_FAILED"
            return "Sorry, I couldn't complete that booking right now."

    def _record_fallback_history(self, user_text: str, reply: str) -> None:
        try:
            from google.genai import types
            history = self.chat.get_history() if self.chat else None
            if isinstance(history, list):
                user_turn = user_text.strip() or "Hello"
                history.append(types.Content(role="user", parts=[types.Part.from_text(text=user_turn)]))
                history.append(types.Content(role="model", parts=[types.Part.from_text(text=reply)]))
        except Exception:
            pass

    def _extract_fallback_intent(self, user_text: str) -> dict[str, Any]:
        lower = re.sub(r"\s+", " ", user_text.lower()).strip()

        # Specialty extraction (longest alias match)
        matched_specialty = None
        best_len = 0
        for spec in SPECIALTY_CATALOG.values():
            for alias in spec["aliases"]:
                if re.search(rf"\b{re.escape(alias)}\b", lower) and len(alias) > best_len:
                    matched_specialty = alias
                    best_len = len(alias)

        # City extraction
        matched_city = None
        city_match = re.search(
            r"\b(?:in|at|near|from|to|try|around)\s+([a-z]{3,25})(?:\s+(?:for|on|today|tomorrow|instead|please|and))?",
            lower,
        )
        stop_words = {
            "the", "my", "this", "that", "morning", "afternoon", "evening", "today",
            "tomorrow", "book", "slot", "appointment", "doctor", "check", "find",
        }
        if city_match and city_match.group(1) not in stop_words:
            matched_city = city_match.group(1).title()
        else:
            for alias in list(LOCATION_SPELLING_ALIASES.keys()) + list(LOCATION_SPELLING_ALIASES.values()):
                if re.search(rf"\b{re.escape(alias)}\b", lower):
                    matched_city = alias.title()
                    break
            if not matched_city:
                try:
                    from org_models import Organization
                    for org in self.db.query(Organization.city).filter(Organization.is_deleted.is_(False)).all():
                        if org.city and re.search(rf"\b{re.escape(org.city.lower())}\b", lower):
                            matched_city = org.city
                            break
                except Exception:
                    pass

        # Date extraction
        matched_date = None
        if "day after tomorrow" in lower:
            matched_date = parse_preferred_date("day after tomorrow")
        elif "tomorrow" in lower:
            matched_date = parse_preferred_date("tomorrow")
        elif "today" in lower:
            matched_date = parse_preferred_date("today")
        else:
            iso_match = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", lower)
            if iso_match:
                matched_date = iso_match.group(1)

        # Time extraction
        matched_time = None
        time_match = re.search(r"\b(\d{1,2}(?::\d{2})?\s*(?:am|pm))\b", lower)
        if time_match:
            matched_time = time_match.group(1).upper()
        else:
            for tod in ("morning", "afternoon", "evening"):
                if tod in lower:
                    matched_time = tod
                    break

        return {
            "specialty": matched_specialty,
            "city": matched_city,
            "date": matched_date,
            "preferred_time": matched_time,
        }

    def _format_medicine_alternatives_response(self, data: dict[str, Any], *, savings_focus: bool = False) -> str:
        if data.get("status") != "success":
            return data.get("message") or "I couldn't find any prescriptions on your profile."
        summary = data.get("summary") or {}
        items = data.get("items") or []
        if not items:
            return "Your latest prescription has no extracted medicines yet, or it still requires manual review."

        uncertain = [i for i in items if i.get("uncertain_extraction")]
        if uncertain and len(uncertain) == len(items):
            return (
                "Your latest uploaded prescription needs manual confirmation before I can check affordable alternatives, "
                "so I don't guess any medicines or prices. Please review it in Medical Records."
            )

        savings_inr = summary.get("potential_savings_inr")
        savings_pct = summary.get("potential_savings_pct")
        with_alts = [i for i in items if i.get("alternatives")]
        if not with_alts:
            return "I checked your latest prescription against verified sources, and no verified equivalent alternatives are available right now."

        highlights = []
        for item in with_alts[:2]:
            best = item["best_alternative"]
            price_txt = f" at ₹{best['unit_price_inr']} per unit" if best.get("unit_price_inr") is not None else ""
            highlights.append(f"for {item['original_medicine']}, {best['product_name']}{price_txt}")

        if savings_focus and savings_inr is not None:
            return (
                f"You could potentially save ₹{savings_inr:g} ({savings_pct}%)"
                + (f" across {summary.get('priced_savings_items')} medicine(s) on your latest prescription, " if summary.get("priced_savings_items") else ", ")
                + f"such as {', '.join(highlights)}. Doctor or pharmacist approval is required before switching."
            )
        savings_part = (
            f" Potential savings are around ₹{savings_inr:g} ({savings_pct}%)."
            if savings_inr is not None
            else ""
        )
        return (
            f"I found verified alternatives for {len(with_alts)} medicine(s) on your latest prescription: "
            f"{'; '.join(highlights)}.{savings_part} You can request doctor or pharmacist approval in Prescriptions."
        )

    def _format_location_response(self, data: dict[str, Any]) -> str:
        if data.get("status") != "success":
            return data.get("message") or "I couldn't find a consultation location."
        doc = _format_doctor_name(data.get("doctor_name"))
        if data.get("is_telemedicine"):
            return f"Your appointment with {doc} is a Telemedicine online consultation, so no hospital visit is needed."
        loc = data.get("location") or {}
        name = loc.get("location_name") or "the clinic"
        branch = f" ({loc['branch_name']})" if loc.get("branch_name") and loc.get("branch_name") not in name else ""
        addr = loc.get("full_address") or loc.get("address") or "address not listed"
        landmark = f" Landmark: {loc['landmark']}." if loc.get("landmark") else ""
        warn = f" Note: {data['location_change_notice']}" if data.get("location_change_required") else ""
        return f"Your appointment with {doc} is at {name}{branch}, {addr}.{landmark}{warn}"

    def _format_navigation_confirmation(self, data: dict[str, Any]) -> str:
        status = data.get("status")
        if status in ("not_found", "telemedicine", "location_change_pending", "error"):
            return data.get("message") or "Navigation is not available for that appointment."
        dest = data.get("destination_name") or "the hospital"
        addr = data.get("full_address") or ""
        self.state["pending_navigation"] = {
            "appointment_uid": data.get("appointment_uid"),
            "destination_name": dest,
            "branch_name": data.get("branch_name"),
            "full_address": addr,
            "directions_url": data.get("directions_url"),
            "view_url": data.get("view_url"),
            "has_coordinates": data.get("has_coordinates"),
            "coordinate_warning": data.get("coordinate_warning"),
        }
        warn = f" ({data['coordinate_warning']})" if data.get("coordinate_warning") else ""
        return (
            f"Your appointment is at {dest}, {addr}.{warn} "
            "Would you like me to open Google Maps directions now?"
        )

    def _try_resilient_fallback(self, user_text: str, confirmed_booking: dict[str, Any] | None) -> str | None:
        """Handle real patient booking/discovery turns cleanly when Gemini hits transient 503/429/timeout."""
        text = (user_text or "").strip()
        lower = text.lower()

        if text == "":
            return "Hey there! I'm VRITAN Voice. Tell me what kind of doctor you're looking for, your city, or ask me to check your appointments."

        # Execute confirmed booking safely
        if confirmed_booking is not None:
            try:
                r = json.loads(self.tools_handler.book_appointment(**confirmed_booking))
                if r.get("status") == "success":
                    self.state["appointment_state"] = "BOOKED"
                    apt_info = r.get("appointment") or {}
                    token_str = f" Your token is {apt_info['token']}." if apt_info.get("token") else ""
                    return (
                        f"You're all set! Your appointment has been booked successfully for "
                        f"{confirmed_booking['date']} at {confirmed_booking['time']}.{token_str}"
                    )
                self.state["appointment_state"] = "BOOKING_FAILED"
                return r.get("message") or "Sorry, I couldn't complete that booking right now."
            except Exception:
                self.state["appointment_state"] = "BOOKING_FAILED"
                return "Sorry, I couldn't complete that booking right now."

        if "cancel" in lower and "appointment" in lower:
            return self._confirm_appointment_change("cancel_appointment", {})

        if any(p in lower for p in ("save on my medicine", "save on medicine", "how much could i save", "savings on")):
            r = json.loads(self.tools_handler.find_affordable_medicine_alternatives())
            return self._format_medicine_alternatives_response(r, savings_focus=True)

        if any(p in lower for p in ("affordable alternative", "medicine alternative", "generic alternative", "cheaper medicine", "latest prescription")):
            r = json.loads(self.tools_handler.find_affordable_medicine_alternatives())
            return self._format_medicine_alternatives_response(r, savings_focus=False)

        if any(p in lower for p in ("navigate to", "directions to", "open maps", "take me to")):
            r = json.loads(self.tools_handler.prepare_hospital_navigation())
            return self._format_navigation_confirmation(r)

        if any(p in lower for p in ("consultation location", "where is the hospital", "where is my appointment", "hospital location", "clinic location", "doctor's location", "doctors location")):
            r = json.loads(self.tools_handler.get_consultation_location())
            return self._format_location_response(r)

        if any(phrase in lower for phrase in ("my appointment", "upcoming appointment", "check appointment", "booked appointment", "show appointment")):
            r = json.loads(self.tools_handler.get_my_appointments())
            apps = r.get("appointments", [])
            if not apps:
                return "You don't have any upcoming appointments right now. Want me to help you find a doctor?"
            upcoming = [a for a in apps if a.get("status") in ("Confirmed", "Booked", "Upcoming", "Rescheduled")]
            shown = upcoming[0] if upcoming else apps[0]
            doc_label = _format_doctor_name(shown.get("doctor_name"))
            hosp = f" at {shown['hospital_name']}" if shown.get("hospital_name") else ""
            return f"You have an appointment with {doc_label}{hosp} on {shown['date']} at {shown['time']} ({shown['status']})."

        intent = self._extract_fallback_intent(text)
        has_search_clue = bool(
            intent["specialty"] or intent["city"] or intent["date"] or intent["preferred_time"]
            or any(w in lower for w in ("appointment", "doctor", "slot", "book", "available", "specialist"))
        )
        if not has_search_clue:
            return None

        # Slot selection from previous options
        if intent["preferred_time"] and self.state.get("candidate_options") and not intent["specialty"] and not intent["city"]:
            top_opt = self.state["candidate_options"][0]
            for slot in top_opt.get("available_slots") or []:
                if intent["preferred_time"].lower() in slot["time"].lower():
                    sel = json.loads(self.tools_handler.select_appointment_slot(
                        doctor_id=top_opt["doctor_id"],
                        date=top_opt["date"],
                        time=slot["time"],
                        slot_id=slot["slot_id"],
                    ))
                    if sel.get("success"):
                        self.current_offer = sel
                        self.state.update({
                            "doctor": sel.get("doctor_id"),
                            "department": sel.get("department_id"),
                            "branch": sel.get("branch_id"),
                            "organization": sel.get("organization_id"),
                            "date": sel.get("date"),
                            "time": sel.get("time"),
                            "slot": sel.get("slot_id"),
                            "appointment_type": sel.get("appointment_type"),
                            "appointment_state": "READY_FOR_CONFIRMATION",
                        })
                        return self._format_discovery_response(sel)

        specialty = intent["specialty"] or self.state["preferences"].get("specialty")
        city = intent["city"] or self.state["preferences"].get("city")
        date_val = intent["date"]
        if not specialty:
            return "Sure! Which type of doctor or specialty are you looking for, and in which city?"

        self._update_preferences({"specialty": specialty, "city": city, "date": date_val, "preferred_time": intent["preferred_time"]})
        r = json.loads(self.tools_handler.find_doctor_appointment(
            specialty=specialty,
            date=date_val,
            city=city,
            preferred_time=intent["preferred_time"],
        ))
        if r.get("success"):
            self.current_offer = r
            self.state.update({
                "doctor": r.get("doctor_id"),
                "department": r.get("department_id"),
                "branch": r.get("branch_id"),
                "organization": r.get("organization_id"),
                "date": r.get("date"),
                "time": r.get("time"),
                "slot": r.get("slot_id"),
                "appointment_type": r.get("appointment_type"),
                "appointment_state": "READY_FOR_CONFIRMATION",
                "candidate_options": r.get("options") or [],
            })
        return self._format_discovery_response(r)

    def _fallback_rule_based_processor(self, user_text: str) -> str:
        """Deterministic state machine used by unit tests when Gemini is mocked."""
        text = user_text.lower()
        positive_words = ["yes", "confirm", "book it", "sure", "okay", "do it", "yeah"]

        if self.state["appointment_state"] == "READY_FOR_CONFIRMATION":
            if any(w in text for w in positive_words):
                self.state["appointment_state"] = "CONFIRMED"
            else:
                self.state["appointment_state"] = "CANCELLED"
                return "Okay, I have cancelled the booking."

        if self.state["appointment_state"] == "CONFIRMED":
            self.state["appointment_state"] = "BOOKING"
            try:
                res = self.tools_handler.book_appointment(
                    doctor_id=self.state["doctor"],
                    department_id=self.state["department"],
                    branch_id=self.state["branch"],
                    organization_id=self.state["organization"],
                    date=self.state["date"],
                    time=self.state["time"],
                    slot_id=self.state["slot"],
                    appointment_type=self.state["appointment_type"] or "Hospital",
                )
                r = json.loads(res)
                if r.get("status") == "success":
                    self.state["appointment_state"] = "BOOKED"
                    return "Your appointment has been booked successfully"
                self.state["appointment_state"] = "BOOKING_FAILED"
                return "I'm sorry, I couldn't complete the booking right now."
            except Exception:
                self.state["appointment_state"] = "BOOKING_FAILED"
                return "I'm sorry, I couldn't complete the booking right now."

        if "cardiologist" in text:
            orgs = json.loads(self.tools_handler.search_organizations(name="Apollo"))
            if orgs.get("organizations"):
                org_id = orgs["organizations"][0]["id"]
                branches = json.loads(self.tools_handler.search_branches(org_id))
                if branches.get("branches"):
                    branch_id = branches["branches"][0]["id"]
                    depts = json.loads(self.tools_handler.search_departments(branch_id))
                    if depts.get("departments"):
                        dept_id = depts["departments"][0]["id"]
                        docs = json.loads(self.tools_handler.search_doctors(dept_id))
                        if docs.get("doctors"):
                            doc_id = docs["doctors"][0]["id"]
                            tomorrow = (datetime.datetime.now() + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
                            slots = json.loads(self.tools_handler.find_available_slots(doc_id, tomorrow))
                            if slots.get("slots"):
                                slot = slots["slots"][0]
                                self.state.update({
                                    "organization": org_id,
                                    "branch": branch_id,
                                    "department": dept_id,
                                    "doctor": doc_id,
                                    "date": tomorrow,
                                    "time": slot["time"],
                                    "slot": slot["id"],
                                    "appointment_type": "Hospital",
                                    "appointment_state": "READY_FOR_CONFIRMATION",
                                })
                                return f"I found Dr. {docs['doctors'][0]['name']} at {orgs['organizations'][0]['name']} tomorrow at {slot['time']}. Would you like me to book this appointment?"
            return "I couldn't find an available cardiologist."

        return f"Hello {self.patient.full_name}. I'm your VRITAN voice assistant. I can help you find doctors, check your appointments, and book an appointment. How can I help?"
