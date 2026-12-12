import React, { useState, useEffect } from 'react';
import { useLocationContext } from '../../context/LocationContext';
import {
  getOrchestratorDecision,
  type FinalDecisionObjectContract,
  type EvidenceItemContract,
} from '../../services/api';
import './DecisionIntelligence.css';

interface DecisionStep {
  stepNum: string;
  title: string;
  subtitle: string;
  desc: string;
  badge: string;
}

const decisionSteps: DecisionStep[] = [
  { stepNum: '01', title: 'User Question', subtitle: 'Multilingual Ingestion', desc: 'Accepts natural coastal language in English, Telugu, Hindi, or Romanized transliterations with intent extraction.', badge: 'VOICE / TEXT' },
  { stepNum: '02', title: 'Domain Agents', subtitle: 'Dynamic Dispatch', desc: 'Central orchestrator routes operational parameters to relevant specialized domain agents.', badge: '6 DOMAINS' },
  { stepNum: '03', title: 'Marine Telemetry', subtitle: 'Physical Observations', desc: 'Collectors fetch live wave metrics, atmospheric observations, and Sentinel-3 bio-optics.', badge: 'GROUND TRUTH' },
  { stepNum: '04', title: 'Evidence Fusion', subtitle: 'Provenance Synthesis', desc: 'Normalizes observation timestamps, spatial proximity vectors, and cross-agent telemetry correlation.', badge: 'DATA FUSION' },
  { stepNum: '05', title: 'Safety Analysis', subtitle: 'Deterministic Guardrails', desc: 'PostGIS spatial geofencing applies non-overridable safety rules for restricted zones and cyclone buffers.', badge: 'SAFETY FIRST' },
  { stepNum: '06', title: 'Decision & Refuge', subtitle: 'Explainable Outcome', desc: 'Assigns Suitable, Caution, or Not Recommended status with designated nearest safe harbor refuge.', badge: 'DECISION' },
];

export const DecisionIntelligence: React.FC = () => {
  const { selectedLocation, activeValidation } = useLocationContext();
  const [liveDecision, setLiveDecision] = useState<FinalDecisionObjectContract | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(false);

  const locName = selectedLocation?.city || selectedLocation?.name || activeValidation?.location_name || 'Visakhapatnam';
  const latitude = activeValidation?.latitude ?? selectedLocation?.lat ?? 17.6868;
  const longitude = activeValidation?.longitude ?? selectedLocation?.lon ?? 83.2185;

  useEffect(() => {
    let isMounted = true;
    setIsLoading(true);
    getOrchestratorDecision(
      `Can I go fishing from ${locName} today?`,
      latitude,
      longitude
    )
      .then((res) => {
        if (isMounted) {
          setLiveDecision(res);
        }
      })
      .catch((err) => {
        console.warn('DecisionIntelligence live fetch warning:', err);
      })
      .finally(() => {
        if (isMounted) setIsLoading(false);
      });

    return () => {
      isMounted = false;
    };
  }, [locName, latitude, longitude]);

  const evidenceItems: EvidenceItemContract[] = liveDecision?.evidence || [];
  const contributionTrace = liveDecision?.agent_contribution_trace || {};
  const conflictingEvidence = liveDecision?.conflicting_evidence || [];
  const guardrailActions = liveDecision?.guardrail_actions || [];

  return (
    <section id="decision-intelligence" className="decision-intelligence-section">
      <div className="container">
        {/* Section Header */}
        <div className="decision-header">
          <div className="decision-title-block">
            <span className="section-tag">MULTI-AGENT EVIDENCE REASONING</span>
            <h2 className="decision-main-title">Decision Intelligence — {locName}</h2>
            <p className="decision-subtitle">
              {liveDecision?.summary ||
                'Every operational recommendation is produced through an audit-traceable pipeline grounded in ocean physics, remote sensing, and deterministic safety rules.'}
            </p>
          </div>

          <div className="decision-badge">
            <span className="live-dot pulse"></span>
            <span className="badge-text">
              {isLoading
                ? 'ORCHESTRATING LIVE DECISION...'
                : liveDecision
                ? `${liveDecision.decision.toUpperCase()} • RISK: ${liveDecision.risk_level || 'EVALUATED'} • ${liveDecision.safety_status} (${liveDecision.confidence}% CONFIDENCE)`
                : 'EVIDENCE PROVENANCE ENGINE ACTIVE'}
            </span>
          </div>
        </div>

        {/* Pipeline Communication Flow Ribbon */}
        <div className="pipeline-flow-banner">
          <span className="flow-step-tag">QUESTION</span>
          <span className="flow-arrow">→</span>
          <span className="flow-step-tag">AGENTS ({liveDecision?.agents_consulted_count ?? 0})</span>
          <span className="flow-arrow">→</span>
          <span className="flow-step-tag">DATA ({evidenceItems.length} ITEMS)</span>
          <span className="flow-arrow">→</span>
          <span className="flow-step-tag">
            FUSION {conflictingEvidence.length > 0 ? `(${conflictingEvidence.length} CONFLICT)` : ''}
          </span>
          <span className="flow-arrow">→</span>
          <span className="flow-step-tag">SAFETY ({liveDecision?.safety_status || 'VERIFIED'})</span>
          <span className="flow-arrow">→</span>
          <span className="flow-step-tag highlight">DECISION: {liveDecision?.decision || 'EVALUATING'}</span>
        </div>

        {/* Agent Contribution Trace & Guardrails Summary */}
        {liveDecision && (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))', gap: '1rem', marginBottom: '1.5rem' }}>
            <div className="evidence-provenance-card">
              <div className="ev-top">
                <span className="ev-factor">Agent Contribution Trace</span>
                <span className="ev-agent-pill">
                  {liveDecision.agents_consulted_count} Consulted
                  {liveDecision.execution_duration_ms != null ? ` (${Math.round(liveDecision.execution_duration_ms)} ms)` : ''}
                </span>
              </div>
              <div style={{ fontSize: '0.85rem', lineHeight: 1.5, marginTop: '0.5rem' }}>
                {Object.keys(contributionTrace).length > 0 ? (
                  Object.entries(contributionTrace).map(([agName, traceStr]) => (
                    <div key={agName} style={{ marginBottom: '0.35rem' }}>
                      <strong>{agName}:</strong> {traceStr}
                    </div>
                  ))
                ) : (
                  liveDecision.agents_consulted.map((ag) => (
                    <div key={ag.agent_name} style={{ marginBottom: '0.35rem' }}>
                      <strong>{ag.agent_name} ({ag.status}):</strong> {ag.findings?.[0] || ag.summary}
                    </div>
                  ))
                )}
              </div>
            </div>

            <div className="evidence-provenance-card">
              <div className="ev-top">
                <span className="ev-factor">Guardrail Actions & Conflict Detection</span>
                <span className="ev-agent-pill">{liveDecision.safety_status}</span>
              </div>
              <div style={{ fontSize: '0.85rem', lineHeight: 1.5, marginTop: '0.5rem' }}>
                {guardrailActions.map((act, idx) => (
                  <div key={idx} style={{ marginBottom: '0.35rem' }}>
                    🛡️ {act}
                  </div>
                ))}
                {conflictingEvidence.map((conf, idx) => (
                  <div key={idx} style={{ marginBottom: '0.35rem', color: '#dc2626' }}>
                    ⚡ <strong>Conflict Detected:</strong> {conf}
                  </div>
                ))}
                {liveDecision.limitations && liveDecision.limitations.length > 0 && (
                  <div style={{ marginTop: '0.35rem', color: '#64748b' }}>
                    <strong>Limitations:</strong> {liveDecision.limitations.slice(0, 2).join(' • ')}
                  </div>
                )}
              </div>
            </div>
          </div>
        )}

        {/* 6-Stage Visual Flow */}
        <div className="decision-flow-grid">
          {decisionSteps.map((step, idx) => (
            <div key={step.stepNum} className="decision-step-card">
              <div className="step-card-top">
                <span className="step-badge">{step.badge}</span>
                <span className="step-num">{step.stepNum}</span>
              </div>
              <h3 className="step-title">{step.title}</h3>
              <h4 className="step-subtitle">{step.subtitle}</h4>
              <p className="step-desc">{step.desc}</p>
              {idx < decisionSteps.length - 1 && (
                <div className="step-connector">→</div>
              )}
            </div>
          ))}
        </div>

        {/* Live Traceable Evidence Cards Showcase */}
        <div className="evidence-showcase-container">
          <div className="evidence-showcase-header">
            <h3 className="showcase-title">Live Fused Evidence Provenance Cards ({locName})</h3>
            <span className="showcase-tag">
              {liveDecision?.freshness_summary || 'Direct Audit Trail from Consulted Domain Agents'}
            </span>
          </div>

          {evidenceItems.length === 0 ? (
            <div style={{ padding: '1.5rem', textAlign: 'center', color: '#64748b' }}>
              {isLoading ? 'Loading live fused evidence items from orchestrator...' : 'No fused evidence items available for this location.'}
            </div>
          ) : (
            <div className="evidence-cards-grid">
              {evidenceItems.slice(0, 8).map((ev, i) => (
                <div key={i} className="evidence-provenance-card">
                  <div className="ev-top">
                    <span className="ev-factor">{ev.parameter}</span>
                    <span className="ev-agent-pill">{ev.observation_type}</span>
                  </div>

                  <div className="ev-val-row">
                    <span className="ev-val">
                      {ev.value !== null && ev.value !== undefined ? `${ev.value}${ev.unit ? ` ${ev.unit}` : ''}` : 'UNAVAILABLE'}
                    </span>
                  </div>

                  <div className="ev-specs-grid">
                    <div className="ev-spec">
                      <span className="ev-spec-lbl">Source Authority:</span>
                      <span className="ev-spec-val highlight">{ev.source}</span>
                    </div>
                    <div className="ev-spec">
                      <span className="ev-spec-lbl">Observation Time:</span>
                      <span className="ev-spec-val">
                        {ev.timestamp ? new Date(ev.timestamp).toLocaleString() : 'UNAVAILABLE'}
                      </span>
                    </div>
                    <div className="ev-spec">
                      <span className="ev-spec-lbl">Telemetry Freshness:</span>
                      <span className="ev-spec-val">{ev.freshness}</span>
                    </div>
                    <div className="ev-spec">
                      <span className="ev-spec-lbl">Originating Agent:</span>
                      <span className="ev-spec-val">
                        {ev.agent || ev.provenance?.agent || ev.observation_type}
                      </span>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </section>
  );
};
