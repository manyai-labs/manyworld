"""Civic, household, education, production, compute, and communication action handlers."""
from __future__ import annotations

from .daily_time import TimeBudgetError
from .education import EducationError
from .households import HouseholdError
from communications.handlers import CommunicationRejected


class _CivicActionHandlersMixin:
    """Mixin implementing civic, household, education, production, and comms actions."""

    def _do_purchase_production_input(self, tick, actor_id, action, phase):
        if phase != "EXECUTION":
            return {"ok": False, "reason": "supplier purchases may only be placed during EXECUTION"}
        return self.e.production_network.purchase(tick, actor_id, action)

    def _do_install_production_capital(self, tick, actor_id, action, phase):
        if phase != "EXECUTION":
            return {"ok": False, "reason": "capital may only be installed during EXECUTION"}
        return self.e.production_network.install(tick, actor_id, action)

    def _do_set_education_time_plan(self, tick, actor_id, action, phase):
        try:
            result = self.e.daily_time.submit_plan(tick, actor_id, action, education_plan=True)
            if result.get("idempotent"):
                result["idempotent_retry"] = True
            return result
        except (TimeBudgetError, HouseholdError) as error:
            return {"ok": False, "reason": str(error)}

    def _do_enroll_education(self, tick, actor_id, action, phase):
        return self.e.education.apply(tick, actor_id, action["student_id"], action["program_id"], action["request_key"])

    def _do_withdraw_education(self, tick, actor_id, action, phase):
        return self.e.education.withdraw(tick, actor_id, action["enrollment_id"])

    def _do_close_education_school(self, tick, actor_id, action, phase):
        return self.e.education.close_school(tick, actor_id, action["school_id"])

    def _do_post_qualified_job(self, tick, actor_id, action, phase):
        if not self._controls_firm(actor_id, action["firm_id"]):
            return {"ok": False, "reason": "actor does not control a firm"}
        try:
            job_id = self.e.education.post_qualified_job(tick, action)
        except EducationError as error:
            return {"ok": False, "reason": str(error)}
        return {"ok": True, "job_id": job_id}

    def _do_cast_election_vote(self, tick, actor_id, action, phase):
        return self.e.ballots.cast(tick, actor_id, action["ballot_key"], action["choice"])

    def _do_place_estate_unlisted_bid(self, tick, actor_id, action, phase):
        return self.e.estate_unlisted_sales.place_bid(tick, actor_id, action)

    def _do_accept_estate_unlisted_bid(self, tick, actor_id, action, phase):
        return self.e.estate_unlisted_sales.accept(tick, actor_id, action["bid_id"])

    def _do_withdraw_estate_unlisted_bid(self, tick, actor_id, action, phase):
        return self.e.estate_unlisted_sales.withdraw(tick, actor_id, action["bid_id"])

    def _do_place_estate_property_bid(self, tick, actor_id, action, phase):
        return self.e.estate_property_sales.place_bid(tick, actor_id, action)

    def _do_accept_estate_property_bid(self, tick, actor_id, action, phase):
        return self.e.estate_property_sales.accept(tick, actor_id, action["bid_id"])

    def _do_withdraw_estate_property_bid(self, tick, actor_id, action, phase):
        return self.e.estate_property_sales.withdraw(tick, actor_id, action["bid_id"])

    def _do_set_time_plan(self, tick, actor_id, action, phase):
        try:
            return self.e.daily_time.submit_plan(tick, actor_id, action)
        except (TimeBudgetError, HouseholdError) as exc:
            return self._reject(tick, actor_id, action, str(exc), phase)

    def _household_action(self, tick, actor_id, action, phase, operation, *args, **kwargs):
        try:
            return operation(tick, actor_id, *args, **kwargs)
        except HouseholdError as exc:
            return self._reject(tick, actor_id, action, str(exc), phase)

    def _do_propose_partnership(self, tick, actor_id, action, phase):
        return self._household_action(tick, actor_id, action, phase, self.e.families.propose,
                                      "partnership", action["request_key"], partner_id=action["partner_id"])

    def _do_propose_household_move(self, tick, actor_id, action, phase):
        return self._household_action(tick, actor_id, action, phase, self.e.families.propose,
                                      "joint_move", action["request_key"], destination_region_id=action["destination_region_id"])

    def _do_respond_household(self, tick, actor_id, action, phase):
        return self._household_action(tick, actor_id, action, phase, self.e.families.respond,
                                      action["household_decision_id"], action["decision"])

    def _do_cancel_household_proposal(self, tick, actor_id, action, phase):
        return self._household_action(tick, actor_id, action, phase, self.e.families.cancel,
                                      action["household_decision_id"])

    def _do_separate_household(self, tick, actor_id, action, phase):
        return self._household_action(tick, actor_id, action, phase, self.e.families.propose,
                                      "separation", action["request_key"])

    def _do_buy_compute_plan(self, tick, actor_id, action, phase) -> dict:
        return self.e.cognition.buy_compute_plan(tick, actor_id, action.get("tier", ""))

    def _do_cancel_compute_plan(self, tick, actor_id, action, phase) -> dict:
        return self.e.cognition.cancel_compute_plan(tick, actor_id)

    def _do_set_compute_sponsorship(self, tick, actor_id, action, phase) -> dict:
        return self.e.cognition.set_compute_sponsorship(
            tick, actor_id, action.get("tier", ""),
            int(action.get("max_seats", 0)),
            int(action["firm_id"]) if action.get("firm_id") is not None else None,
        )

    def _do_study_skill(self, tick, actor_id, action, phase) -> dict:
        return self.e.cognition.study_skill(
            tick, actor_id, str(action.get("skill_key", "")),
            proposal_id=int(action["_proposal_id"]))

    def _do_send_message(self, tick, actor_id, action, phase) -> dict:
        try:
            return self.communications.send(tick, actor_id, action, phase=phase)
        except CommunicationRejected as exc:
            return {"ok": False, "reason": exc.code}

    def _do_reply_message(self, tick, actor_id, action, phase) -> dict:
        try:
            return self.communications.reply(tick, actor_id, action, phase=phase)
        except CommunicationRejected as exc:
            return {"ok": False, "reason": exc.code}

    def _do_forward_message(self, tick, actor_id, action, phase) -> dict:
        try:
            return self.communications.forward(tick, actor_id, action, phase=phase)
        except CommunicationRejected as exc:
            return {"ok": False, "reason": exc.code}

    def _do_say_public(self, tick, actor_id, action, phase) -> dict:
        text = str(action.get("text", "")).strip()[:500]
        if not text:
            return {"ok": False, "reason": "empty statement"}
        self.store.log_event(tick, "public_statement", {"actor_id": actor_id, "text": text},
                             phase=phase, subject_type="agent", subject_id=actor_id, importance=1.2)
        return {"ok": True}

    def _do_construct_building(self, tick, actor_id, action, phase):
        return self.e.urban.command(tick, actor_id, "construct_building", action)

    def _do_cancel_urban_construction(self, tick, actor_id, action, phase):
        return self.e.urban.command(tick, actor_id, "cancel_urban_construction", action)

    def _do_demolish_building(self, tick, actor_id, action, phase):
        return self.e.urban.command(tick, actor_id, "demolish_building", action)

    def _do_found_university(self, tick, actor_id, action, phase):
        return self.e.education.found_university(tick, actor_id, action)

    def _do_fund_scholarship(self, tick, actor_id, action, phase):
        return self.e.education.fund_scholarship(tick, actor_id, action)

    def _do_charter_city(self, tick, actor_id, action, phase):
        return self.e.regions.charter_city(tick, actor_id, action)

    def _do_build_corridor(self, tick, actor_id, action, phase):
        return self.e.regions.build_corridor(tick, actor_id, action)

    def _do_set_life_plan(self, tick, actor_id, action, phase):
        return self.e.life_plans.upsert(tick, actor_id, action)

    def _do_conduct_trial(self, tick, actor_id, action, phase):
        return self.e.courts.conduct_trial(tick, actor_id, action)

    def _do_publish_article(self, tick, actor_id, action, phase):
        from .journalism import publish_citizen_article
        return publish_citizen_article(self.e, tick, actor_id, action)

    def _do_run_for_office(self, tick, actor_id, action, phase):
        return self.e.politics.run_for_office(tick, actor_id, action)

    def _do_make_campaign_promise(self, tick, actor_id, action, phase):
        return self.e.politics.make_campaign_promise(tick, actor_id, action)

    def _do_bid_bankrupt_asset(self, tick, actor_id, action, phase):
        return self.e.distress.bid_asset(tick, actor_id, action, phase=phase)

    def _do_file_personal_bankruptcy(self, tick, actor_id, action, phase):
        return self.e.credit_bureau.file_bankruptcy(tick, actor_id, action, phase=phase)

    def _do_apply_business_permit(self, tick, actor_id, action, phase) -> dict:
        return self.e.city.apply_business_permit(tick, actor_id, action)

    def _do_attend_civic_appointment(self, tick, actor_id, action, phase) -> dict:
        return self.e.city.attend_appointment(
            tick, actor_id, int(action["appointment_id"]))

    def _do_decide_business_permit(self, tick, actor_id, action, phase) -> dict:
        return self.e.city.decide_business_permit(
            tick,
            actor_id,
            int(action["case_id"]),
            str(action["decision"]),
            str(action["reason_code"]),
        )

    def _do_specify_construction_materials(self, tick, actor_id, action, phase) -> dict:
        if phase != "EXECUTION":
            return {"ok": False, "reason": "construction contracts require EXECUTION"}
        return self.e.housing.specify(tick, actor_id, action)

    def _do_rent_construction_home(self, tick, actor_id, action, phase) -> dict:
        if phase != "EXECUTION":
            return {"ok": False, "reason": "rent contracts require EXECUTION"}
        return self.e.housing.rent(tick, actor_id, action)

    def _do_propose_construction(self, tick, actor_id, action, phase) -> dict:
        return self.e.construction.propose(tick, actor_id, action)

    def _do_apply_construction_permit(
        self, tick, actor_id, action, phase,
    ) -> dict:
        return self.e.construction.apply_permit(tick, actor_id, action)

    def _do_decide_construction_permit(
        self, tick, actor_id, action, phase,
    ) -> dict:
        return self.e.construction.decide_permit(tick, actor_id, action)

    def _do_contribute_construction_funding(
        self, tick, actor_id, action, phase,
    ) -> dict:
        return self.e.construction.contribute_funding(tick, actor_id, action)

    def _do_perform_construction_work(
        self, tick, actor_id, action, phase,
    ) -> dict:
        return self.e.construction.perform_work(tick, actor_id, action)

    def _do_cancel_construction(self, tick, actor_id, action, phase) -> dict:
        return self.e.construction.cancel(tick, actor_id, action)
