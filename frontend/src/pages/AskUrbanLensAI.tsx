import React, { useState, useRef, useEffect, useCallback } from 'react';
import { Send, Loader2, Bot, User, Zap, MapPin, Thermometer, Leaf, AlertTriangle, BarChart2, RefreshCw } from 'lucide-react';
import { postChat, getWards, type ChatResponse, type ToolCallTrace } from '../api/api';
import { useApi } from '../hooks/useApi';
import styles from './AskUrbanLensAI.module.css';

interface Message {
  role: 'user' | 'ai';
  text: string;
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
  { icon: <Thermometer size={16} />, text: 'Why is this area so hot?' },
  { icon: <BarChart2 size={16} />, text: 'Show me the top 5 hottest areas in Pune.' },
  { icon: <Leaf size={16} />, text: 'What happens if NDVI increases by 0.2?' },
  { icon: <MapPin size={16} />, text: 'What are the key heat drivers in Hadapsar?' },
  { icon: <Zap size={16} />, text: 'Which wards have the worst heat vulnerability?' },
  { icon: <BarChart2 size={16} />, text: 'Explain the SHAP values for the hottest ward.' },
];

export default function AskUrbanLensAI() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const { data: wardsData, execute: fetchWards } = useApi(useCallback(getWards, []));
  
  useEffect(() => {
    fetchWards();
  }, [fetchWards]);

  // Auto-scroll on new message
  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages, loading]);

  const handleSend = async (customText?: string) => {
    const text = (customText ?? input).trim();
    if (!text || loading) return;

    setInput('');
    setMessages(prev => [...prev, { role: 'user', text }]);
    setLoading(true);

    try {
      const res: ChatResponse = await postChat({ message: text, lon: PUNE_LON, lat: PUNE_LAT });
      setMessages(prev => [...prev, {
        role: 'ai',
        text: res.response,
        meta: {
          tools_called: res.tools_called,
          agent_iterations: res.agent_iterations,
          total_latency_s: res.total_latency_s,
          tool_call_trace: res.tool_call_trace,
        }
      }]);
    } catch (err: unknown) {
      const isTimeout = err instanceof Error && (err.message.includes('timeout') || err.message.includes('Network Error'));
      const errText = isTimeout
        ? '⚠️ The AI backend (Ollama) is not responding. Make sure Ollama is running locally with `ollama run llama3.2:3b`.'
        : `⚠️ Could not reach the AI backend: ${err instanceof Error ? err.message : 'Unknown error'}.`;
      setMessages(prev => [...prev, { role: 'ai', text: errText }]);
    } finally {
      setLoading(false);
      inputRef.current?.focus();
    }
  };

  const clearChat = () => setMessages([]);

  return (
    <div className={styles.pageWrap}>
      {/* Sidebar panel with info */}
      <aside className={styles.sidebar}>
        <div className={styles.sidebarHeader}>
          <Bot size={24} color="#10b981" />
          <h2>UrbanLensAI</h2>
        </div>
        <p className={styles.sidebarDesc}>
          An agentic AI assistant grounded in real Pune environmental data. It calls the actual prediction model, SHAP engine, hotspot API, and simulation backend — no fabricated values.
        </p>

        <div className={styles.capabilityList}>
          <div className={styles.capabilityItem}>
            <Thermometer size={16} color="#ef4444" />
            <span>LST predictions from our Random Forest model</span>
          </div>
          <div className={styles.capabilityItem}>
            <BarChart2 size={16} color="#8b5cf6" />
            <span>SHAP TreeExplainer feature attribution</span>
          </div>
          <div className={styles.capabilityItem}>
            <MapPin size={16} color="#3b82f6" />
            <span>City-wide hotspot rankings</span>
          </div>
          <div className={styles.capabilityItem}>
            <Zap size={16} color="#eab308" />
            <span>What-if scenario simulation</span>
          </div>
          <div className={styles.capabilityItem}>
            <Leaf size={16} color="#16a34a" />
            <span>Ward-level statistics (15 real wards)</span>
          </div>
        </div>

        <div className={styles.sidebarDivider} />

        <h3 className={styles.suggestionsTitle}>Try asking:</h3>
        <div className={styles.suggestionsList}>
          {SUGGESTED_QUESTIONS.map((q, i) => (
            <button
              key={i}
              className={styles.suggestionBtn}
              onClick={() => handleSend(q.text)}
              disabled={loading}
            >
              {q.icon}
              <span>{q.text}</span>
            </button>
          ))}
        </div>

        <div className={styles.sidebarDivider} />

        <div className={styles.wardsCounter}>
          <MapPin size={14} color="#64748b" />
          <span>{wardsData ? `${wardsData.length} wards indexed` : 'Loading wards...'}</span>
        </div>

        <div className={styles.disclaimer}>
          <AlertTriangle size={12} />
          <span>AI responses are grounded in the model backend. Real-world conditions may vary.</span>
        </div>
      </aside>

      {/* Main chat panel */}
      <main className={styles.chatPanel}>
        <div className={styles.chatHeader}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem' }}>
            <Bot size={22} color="#10b981" />
            <div>
              <div className={styles.chatHeaderTitle}>Ask UrbanLensAI</div>
              <div className={styles.chatHeaderSub}>Grounded in real Pune data · Powered by Ollama LLM + Random Forest model</div>
            </div>
          </div>
          {messages.length > 0 && (
            <button className={styles.clearBtn} onClick={clearChat} title="Clear conversation">
              <RefreshCw size={16} /> Clear
            </button>
          )}
        </div>

        {/* Message History */}
        <div className={styles.messages} ref={scrollRef}>
          {messages.length === 0 && (
            <div className={styles.emptyChat}>
              <Bot size={48} color="#10b981" style={{ marginBottom: '1rem', opacity: 0.6 }} />
              <p>Start a conversation about Pune's urban heat environment.</p>
              <p style={{ fontSize: '0.85rem', color: '#94a3b8', marginTop: '0.5rem' }}>
                This assistant uses real backend tools — results are derived from the model, not guessed.
              </p>
            </div>
          )}

          {messages.map((msg, idx) => (
            <div key={idx} className={`${styles.messageBubble} ${msg.role === 'user' ? styles.userBubble : styles.aiBubble}`}>
              <div className={styles.messageAvatar}>
                {msg.role === 'user' ? <User size={16} /> : <Bot size={16} />}
              </div>
              <div className={styles.messageContent}>
                <div className={styles.messageText}>{msg.text}</div>
                
                {/* Tool call metadata — show when AI responded with real tools */}
                {msg.role === 'ai' && msg.meta && msg.meta.tools_called && msg.meta.tools_called.length > 0 && (
                  <div className={styles.metaBadges}>
                    {msg.meta.tools_called.map(tool => (
                      <span key={tool} className={styles.toolBadge}>{tool}</span>
                    ))}
                    {msg.meta.agent_iterations != null && (
                      <span className={styles.metaInfo}>{msg.meta.agent_iterations} agent step{msg.meta.agent_iterations !== 1 ? 's' : ''}</span>
                    )}
                    {msg.meta.total_latency_s != null && (
                      <span className={styles.metaInfo}>{msg.meta.total_latency_s.toFixed(1)}s</span>
                    )}
                  </div>
                )}
              </div>
            </div>
          ))}

          {loading && (
            <div className={`${styles.messageBubble} ${styles.aiBubble}`}>
              <div className={styles.messageAvatar}><Bot size={16} /></div>
              <div className={styles.messageContent}>
                <div className={styles.thinkingIndicator}>
                  <Loader2 size={14} className={styles.spin} />
                  <span>Querying backend tools...</span>
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Input Row */}
        <div className={styles.inputRow}>
          <input
            ref={inputRef}
            className={styles.chatInput}
            placeholder="Ask about Pune ward temperatures, NDVI, hotspots, simulations..."
            value={input}
            onChange={e => setInput(e.target.value)}
            onKeyDown={e => e.key === 'Enter' && !e.shiftKey && handleSend()}
            disabled={loading}
          />
          <button
            className={styles.sendBtn}
            onClick={() => handleSend()}
            disabled={loading || !input.trim()}
            title="Send message"
          >
            {loading ? <Loader2 size={20} className={styles.spin} /> : <Send size={20} />}
          </button>
        </div>
      </main>
    </div>
  );
}
