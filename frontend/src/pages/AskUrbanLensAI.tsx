import { useState, useRef, useEffect } from 'react';
import {
  SendHorizontal,
  LoaderCircle,
  Bot,
  CircleUserRound,
  FlaskConical,
  MapPinned,
  ThermometerSun,
  ChartNoAxesCombined,
  Brain,
  BrainCircuit,
  Flame,
  Workflow,
  CircleCheck,
  CircleAlert,
  RefreshCw,
  ChevronDown,
  ChevronRight,
  Clock,
} from 'lucide-react';
import { ICON_SIZES, ICON_STROKE, ICON_COLORS } from '../components/IconSystem';
import { postChat, type ChatResponse, type ToolCallTrace } from '../api/api';
import styles from './AskUrbanLensAI.module.css';

interface Message {
  role: 'user' | 'ai';
  text: string;
  isError?: boolean;
  retryQuery?: string;
  meta?: {
    tools_called?: string[];
    agent_iterations?: number;
    total_latency_s?: number;
    tool_call_trace?: ToolCallTrace[];
  };
}

// Pune city center as default grounding coordinates
const PUNE_LON = 73.8567;
const PUNE_LAT = 18.5204;

const SUGGESTED_QUESTIONS = [
  {
    icon: <Flame size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} color={ICON_COLORS.red} className={styles.suggestionIcon} />,
    text: 'Why is this area so hot?',
  },
  {
    icon: <ChartNoAxesCombined size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} color={ICON_COLORS.purple} className={styles.suggestionIcon} />,
    text: 'Show me the top 5 hottest areas in Pune.',
  },
  {
    icon: <FlaskConical size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} color={ICON_COLORS.teal} className={styles.suggestionIcon} />,
    text: 'What happens if NDVI increases by 0.2?',
  },
  {
    icon: <MapPinned size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} color={ICON_COLORS.cyan} className={styles.suggestionIcon} />,
    text: 'What are the key heat drivers in Hadapsar?',
  },
];

function isTraceError(result: unknown): boolean {
  if (!result || typeof result !== 'object') return false;
  return 'error' in result && Boolean((result as Record<string, unknown>).error);
}

export default function AskUrbanLensAI() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [expandedTraces, setExpandedTraces] = useState<Record<number, boolean>>({});
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  // Auto-scroll on new message
  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages, loading]);

  // Auto-size textarea cleanly between 1 line and max-height
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 112)}px`;
  }, [input]);

  const toggleTrace = (idx: number) => {
    setExpandedTraces(prev => ({ ...prev, [idx]: !prev[idx] }));
  };

  const handleSend = async (customText?: string) => {
    const isFromInput = customText === undefined;
    const text = (customText ?? input).trim();
    if (!text || loading) return;

    if (isFromInput) {
      setInput('');
    }
    setMessages(prev => [...prev, { role: 'user', text }]);
    setLoading(true);

    try {
      const res: ChatResponse = await postChat({ message: text, lon: PUNE_LON, lat: PUNE_LAT });
      setMessages(prev => [
        ...prev,
        {
          role: 'ai',
          text: res.response,
          meta: {
            tools_called: res.tools_called,
            agent_iterations: res.agent_iterations,
            total_latency_s: res.total_latency_s,
            tool_call_trace: res.tool_call_trace,
          },
        },
      ]);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : '';
      const isNetworkDown = msg.includes('Network Error');
      const isTimeout = msg.includes('timeout');
      const errText = isNetworkDown
        ? 'Cannot reach the backend server. Make sure the FastAPI server is running on port 8000.'
        : isTimeout
        ? 'The AI agent timed out. Ollama may be cold-starting — please try again in a few seconds.'
        : `Could not reach the AI backend: ${msg || 'Unknown error'}.`;

      if (isFromInput) {
        setInput(prev => (prev.trim() ? prev : text));
      }
      setMessages(prev => [
        ...prev,
        {
          role: 'ai',
          text: errText,
          isError: true,
          retryQuery: text,
        },
      ]);
    } finally {
      setLoading(false);
      inputRef.current?.focus();
    }
  };

  const clearChat = () => {
    setMessages([]);
    setExpandedTraces({});
  };

  return (
    <div className={styles.pageWrap}>
      {/* Left panel: UrbanLensAI info & suggested prompts */}
      <aside className={styles.sidebar}>
        <div className={styles.sidebarHeader}>
          <Bot size={ICON_SIZES.xl} strokeWidth={ICON_STROKE} color={ICON_COLORS.teal} />
          <h2>UrbanLensAI</h2>
        </div>
        <p className={styles.sidebarDesc}>
          An agentic AI assistant grounded in real Pune environmental data. It calls the actual
          prediction model, SHAP engine, hotspot API, and simulation backend — no fabricated values.
        </p>

        <div className={styles.capabilityList}>
          <div className={styles.capabilityItem}>
            <ThermometerSun size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} color={ICON_COLORS.orange} className={styles.capabilityIcon} />
            <span>LST predictions from our Random Forest model</span>
          </div>
          <div className={styles.capabilityItem}>
            <ChartNoAxesCombined size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} color={ICON_COLORS.purple} className={styles.capabilityIcon} />
            <span>SHAP TreeExplainer feature attribution</span>
          </div>
          <div className={styles.capabilityItem}>
            <Flame size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} color={ICON_COLORS.red} className={styles.capabilityIcon} />
            <span>City-wide hotspot rankings</span>
          </div>
          <div className={styles.capabilityItem}>
            <FlaskConical size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} color={ICON_COLORS.teal} className={styles.capabilityIcon} />
            <span>What-if scenario simulation</span>
          </div>
          <div className={styles.capabilityItem}>
            <MapPinned size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} color={ICON_COLORS.green} className={styles.capabilityIcon} />
            <span>Ward-level statistics (15 real wards)</span>
          </div>
        </div>

        <div className={styles.sidebarDivider} />

        <h3 className={styles.suggestionsTitle}>TRY ASKING:</h3>
        <div className={styles.suggestionsList}>
          {SUGGESTED_QUESTIONS.map((q, i) => (
            <button
              key={i}
              type="button"
              className={styles.suggestionBtn}
              onClick={() => handleSend(q.text)}
              disabled={loading}
            >
              {q.icon}
              <span>{q.text}</span>
            </button>
          ))}
        </div>
      </aside>

      {/* Right panel: Main chat interface */}
      <main className={styles.chatPanel}>
        <div className={styles.chatHeader}>
          <div className={styles.chatHeaderLeft}>
            <BrainCircuit size={ICON_SIZES.lg} strokeWidth={ICON_STROKE} color={ICON_COLORS.purple} />
            <div className={styles.chatHeaderTitle}>Ask UrbanLensAI</div>
          </div>

          <div className={styles.chatHeaderRight}>
            <span
              className={styles.chatModelMeta}
              title="Tool calling: llama3.2:latest | General chat: gemma3:4b"
            >
              Ollama · UrbanLensAI Tools
            </span>
            {messages.length > 0 && (
              <button
                type="button"
                className={styles.clearBtn}
                onClick={clearChat}
                disabled={loading}
                title="Clear conversation"
              >
                <RefreshCw size={ICON_SIZES.xs} strokeWidth={ICON_STROKE} />
                <span>Clear</span>
              </button>
            )}
          </div>
        </div>

        {/* Message History */}
        <div className={styles.messages} ref={scrollRef}>
          {messages.length === 0 && !loading && (
            <div className={styles.emptyChat}>
              <div className={styles.emptyIconRing}>
                <Bot size={ICON_SIZES.feature} strokeWidth={ICON_STROKE} color={ICON_COLORS.teal} />
              </div>
              <p className={styles.emptyTitle}>
                Start a conversation about Pune&apos;s urban heat environment.
              </p>
              <p className={styles.emptySub}>
                This assistant uses real backend tools — results are derived from the model, not
                guessed.
              </p>
            </div>
          )}

          {messages.map((msg, idx) => {
            const traceList = msg.meta?.tool_call_trace ?? [];
            const hasTools = Boolean(msg.meta?.tools_called && msg.meta.tools_called.length > 0);
            const hasMeta =
              msg.role === 'ai' &&
              msg.meta &&
              (hasTools || msg.meta.total_latency_s != null || msg.meta.agent_iterations != null);
            const isTraceOpen = Boolean(expandedTraces[idx]);

            return (
              <div
                key={idx}
                className={`${styles.messageBubble} ${
                  msg.role === 'user' ? styles.userBubble : styles.aiBubble
                }`}
              >
                <div className={styles.messageAvatar}>
                  {msg.role === 'user' ? (
                    <CircleUserRound size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
                  ) : msg.isError ? (
                    <CircleAlert size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.red} />
                  ) : (
                    <Brain size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
                  )}
                </div>
                <div className={styles.messageContent}>
                  <div
                    className={`${styles.messageText} ${msg.isError ? styles.errorText : ''}`}
                  >
                    {msg.text}
                  </div>

                  {msg.isError && msg.retryQuery && (
                    <div className={styles.retryRow}>
                      <button
                        type="button"
                        className={styles.retryBtn}
                        onClick={() => handleSend(msg.retryQuery)}
                        disabled={loading}
                      >
                        <RefreshCw size={ICON_SIZES.xs} strokeWidth={ICON_STROKE} />
                        <span>Retry</span>
                      </button>
                    </div>
                  )}

                  {/* Tool call metadata & expandable trace */}
                  {hasMeta && msg.meta && (
                    <div className={styles.metaWrap}>
                      <div className={styles.metaBadges}>
                        {msg.meta.tools_called?.map((tool, tIdx) => (
                          <span key={`${tool}-${tIdx}`} className={styles.toolBadge}>
                            <Workflow size={ICON_SIZES.xs} strokeWidth={ICON_STROKE} />
                            {tool}
                          </span>
                        ))}
                        {msg.meta.agent_iterations != null && (
                          <span className={styles.metaInfo}>
                            {msg.meta.agent_iterations} agent step
                            {msg.meta.agent_iterations !== 1 ? 's' : ''}
                          </span>
                        )}
                        {msg.meta.total_latency_s != null && (
                          <span className={styles.metaInfo}>
                            <Clock size={ICON_SIZES.xs} strokeWidth={ICON_STROKE} />
                            {msg.meta.total_latency_s.toFixed(1)}s
                          </span>
                        )}
                        {traceList.length > 0 && (
                          <button
                            type="button"
                            className={styles.traceToggleBtn}
                            onClick={() => toggleTrace(idx)}
                            aria-expanded={isTraceOpen}
                          >
                            {isTraceOpen ? (
                              <ChevronDown size={ICON_SIZES.xs} strokeWidth={ICON_STROKE} />
                            ) : (
                              <ChevronRight size={ICON_SIZES.xs} strokeWidth={ICON_STROKE} />
                            )}
                            <span>Trace ({traceList.length})</span>
                          </button>
                        )}
                      </div>

                      {isTraceOpen && traceList.length > 0 && (
                        <div className={styles.traceList}>
                          {traceList.map((trace, traceIdx) => {
                            const errored = isTraceError(trace.result);
                            return (
                              <div key={`${trace.step}-${traceIdx}`} className={styles.traceCard}>
                                <div className={styles.traceCardHeader}>
                                  <span className={styles.traceToolName}>
                                    #{trace.step} · Tool: {trace.tool}
                                  </span>
                                  <div className={styles.traceHeaderRight}>
                                    <span
                                      className={
                                        errored ? styles.traceStatusErr : styles.traceStatusOk
                                      }
                                      style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}
                                    >
                                      {errored ? (
                                        <CircleAlert size={11} strokeWidth={ICON_STROKE} />
                                      ) : (
                                        <CircleCheck size={11} strokeWidth={ICON_STROKE} />
                                      )}
                                      <span>{errored ? 'Error' : 'Success'}</span>
                                    </span>
                                    <span className={styles.traceLatency}>
                                      {trace.latency_s.toFixed(2)}s · Iter {trace.iteration}
                                    </span>
                                  </div>
                                </div>
                                <div className={styles.traceSection}>
                                  <span className={styles.traceLabel}>Arguments</span>
                                  <pre className={styles.traceCode}>
                                    {JSON.stringify(trace.args, null, 2)}
                                  </pre>
                                </div>
                                <div className={styles.traceSection}>
                                  <span className={styles.traceLabel}>Result</span>
                                  <pre className={styles.traceResult}>
                                    {typeof trace.result === 'string'
                                      ? trace.result
                                      : JSON.stringify(trace.result, null, 2)}
                                  </pre>
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              </div>
            );
          })}

          {loading && (
            <div className={`${styles.messageBubble} ${styles.aiBubble}`}>
              <div className={styles.messageAvatar}>
                <Brain size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
              </div>
              <div className={styles.messageContent}>
                <div className={styles.thinkingIndicator}>
                  <LoaderCircle size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} className={`${styles.spin} ${styles.thinkingSpinner}`} />
                  <span>Querying backend tools...</span>
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Message Composer */}
        <div className={styles.inputRow}>
          <textarea
            ref={inputRef}
            rows={1}
            className={styles.chatInput}
            placeholder="Ask about Pune ward temperatures, NDVI, hotspots, simulations..."
            value={input}
            onChange={e => setInput(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                handleSend();
              }
            }}
            disabled={loading}
          />
          <button
            type="button"
            className={styles.sendBtn}
            onClick={() => handleSend()}
            disabled={loading || !input.trim()}
            title="Send message"
            aria-label="Send message"
          >
            {loading ? (
              <LoaderCircle size={ICON_SIZES.lg} strokeWidth={ICON_STROKE} className={styles.spin} />
            ) : (
              <SendHorizontal size={ICON_SIZES.lg} strokeWidth={ICON_STROKE} />
            )}
          </button>
        </div>
      </main>
    </div>
  );
}
