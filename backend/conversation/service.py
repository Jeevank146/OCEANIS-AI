from datetime import datetime, timezone
import logging
from typing import Optional

from sqlalchemy.orm import Session

from conversation.context import (
    ConversationContextManager,
    default_context_manager,
)
from conversation.query_parser import ConversationalQueryParser
from conversation.response_generator import ConversationalResponseGenerator
from conversation.schemas import (
    ConversationQuery,
    ConversationResponse,
)
from orchestrator.service import OrchestratorService
from services.conversational_ai import (
    GroundedConversationalAIService,
    LLMExplanationTelemetry,
)

logger = logging.getLogger("oceanis.conversation.service")


class ConversationService:
    """
    Service gateway for the OCEANIS Conversational Intelligence Layer.
    Coordinates multilingual natural-language understanding, multi-turn session memory,
    authoritative Agent Orchestrator invocation, grounded LLM explanation generation,
    and strict safety decision preservation.
    """

    def __init__(
        self,
        query_parser: Optional[ConversationalQueryParser] = None,
        response_generator: Optional[ConversationalResponseGenerator] = None,
        orchestrator_service: Optional[OrchestratorService] = None,
        context_manager: Optional[ConversationContextManager] = None,
        grounded_ai_service: Optional[GroundedConversationalAIService] = None,
    ):
        self.context_manager = context_manager or default_context_manager
        self.query_parser = query_parser or ConversationalQueryParser(context_manager=self.context_manager)
        self.response_generator = response_generator or ConversationalResponseGenerator()
        self.orchestrator_service = orchestrator_service or OrchestratorService()
        self.grounded_ai_service = grounded_ai_service or GroundedConversationalAIService()

    def process_message(
        self,
        db: Session,
        query: ConversationQuery,
        now: Optional[datetime] = None,
    ) -> ConversationResponse:
        """
        End-to-end processing pipeline for conversational maritime queries.
        """
        now_utc = now or datetime.now(timezone.utc)

        # 1. Parse natural language into normalized intent & structured context
        parsed_query, orch_query = self.query_parser.parse(
            message=query.message,
            conversation_id=query.conversation_id,
            explicit_language=query.language,
            explicit_mode=query.input_mode,
            explicit_location=query.location,
            context_overrides=query.context,
            now=now_utc,
        )

        cid = query.conversation_id or orch_query.context.get("conversation_id")
        session_context = self.context_manager.get_or_create_context(
            conversation_id=cid,
            language=parsed_query.language,
            input_mode=parsed_query.input_mode,
        )

        previous_summary = None
        if session_context.turns:
            previous_summary = session_context.turns[-1].assistant_response

        # 2. Invoke authoritative Agent Orchestrator to obtain canonical FinalDecisionObject
        final_decision = self.orchestrator_service.get_decision(
            db=db,
            query=orch_query,
            now=now_utc,
        )

        # 3. Create backward-compatible OrchestrationResponse without re-running agents
        orchestration_response = self.orchestrator_service.process_query(
            db=db,
            query=orch_query,
            now=now_utc,
            decision_obj=final_decision,
        )

        # 4. Generate grounded natural-language explanation using LLM or deterministic fallback
        try:
            explanation_output = self.grounded_ai_service.explain_decision(
                user_query=query.message,
                decision_obj=final_decision,
                language=parsed_query.language,
                input_mode=parsed_query.input_mode,
                is_follow_up=parsed_query.is_follow_up,
                previous_turn_summary=previous_summary,
            )
            response_text = explanation_output.answer
            key_reasons = explanation_output.key_reasons
            agents_consulted = explanation_output.agents_consulted
            agents_not_consulted = explanation_output.agents_not_consulted
            telemetry = explanation_output.telemetry.model_dump()
        except Exception as exc:
            logger.error(
                "Unexpected failure in grounded explanation service (%s); using response generator.",
                type(exc).__name__,
                exc_info=True,
            )
            response_text = self.response_generator.generate_response(
                orchestration=orchestration_response,
                parsed_query=parsed_query,
            )
            key_reasons = list(final_decision.warnings) + list(final_decision.key_findings)
            agents_consulted = [a.agent_name for a in final_decision.agents_consulted]
            agents_not_consulted = []
            telemetry = LLMExplanationTelemetry(
                llm_provider="deterministic_fallback",
                model="oceanis-deterministic-v4",
                latency_ms=0.0,
                success=True,
                fallback_used=True,
                validation_passed=True,
                prompt_injection_detected=False,
                fallback_reason=f"service_error: {type(exc).__name__}",
            ).model_dump()

        # 5. Update multi-turn session context memory
        self.context_manager.update_context(
            context=session_context,
            user_message=query.message,
            parsed_query=parsed_query,
            orchestration=orchestration_response,
            response_text=response_text,
            final_decision=final_decision.model_dump(),
        )

        # 6. Return complete typed ConversationResponse
        return ConversationResponse(
            conversation_id=session_context.conversation_id,
            language=parsed_query.language,
            input_mode=parsed_query.input_mode,
            parsed_query=parsed_query,
            orchestration=orchestration_response,
            response=response_text,
            safety_status=orchestration_response.decision,
            risk_level=orchestration_response.risk_level,
            confidence=orchestration_response.confidence,
            freshness=orchestration_response.freshness,
            evidence=orchestration_response.evidence,
            warnings=orchestration_response.warnings,
            final_decision=final_decision.model_dump(),
            key_reasons=key_reasons,
            agents_consulted=agents_consulted,
            agents_not_consulted=agents_not_consulted,
            telemetry=telemetry,
            generated_at=now_utc,
        )
