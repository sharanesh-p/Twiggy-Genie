import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { ChatMessage } from '../components/ChatMessage';
import { SendIcon } from '../components/Icons';
import { OrderConfirmationCard } from '../components/OrderConfirmationCard';
import { useApp } from '../context/AppContext';
import { formatINR } from '../utils/formatters';

const SUGGESTED_PROMPTS = [
  'Find South Indian restaurants in Jayanagar',
  'Show vegetarian restaurants',
  'Find meals under ₹200',
  'Show me the menu of Spice Route Kitchen',
  'Add two Mysore Masala Dosas to my cart',
  'Track my latest order',
];

export function ChatPage() {
  const {
    messages,
    pendingConfirmation,
    isSendingChat,
    isConfirmingOrder,
    chatError,
    setChatError,
    health,
    cart,
    sendMessage,
    confirmOrder,
    addItemDirectly,
  } = useApp();

  const [input, setInput] = useState('');
  const [showToolDebug, setShowToolDebug] = useState(false);
  const bottomRef = useRef(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, isSendingChat, pendingConfirmation]);

  const handleSubmit = async (e) => {
    e?.preventDefault();
    const trimmed = input.trim();
    if (!trimmed || isSendingChat) return;
    setInput('');
    await sendMessage(trimmed);
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSubmit();
    }
  };

  const handleAskForMenu = (restaurant) => {
    if (isSendingChat) return;
    sendMessage(`Show me the menu of ${restaurant.name}`);
  };

  const handleAskGenieAdd = (item, restaurantName) => {
    if (isSendingChat) return;
    const fromClause = restaurantName ? ` from ${restaurantName}` : '';
    sendMessage(`Add 1 ${item.name}${fromClause} to my cart`);
  };

  const activePendingToken = pendingConfirmation?.pendingOrder?.confirmation_token || null;
  const lastMsgHasActiveCard =
    messages.length > 0 &&
    messages[messages.length - 1]?.requiresConfirmation &&
    messages[messages.length - 1]?.pendingOrder?.confirmation_token === activePendingToken;

  return (
    <div className="chat-layout">
      <div className="chat-header-bar">
        <div>
          <h1 className="page-title" style={{ fontSize: '1.18rem' }}>
            Genie Food Assistant
          </h1>
          <p className="page-subtitle" style={{ fontSize: '0.82rem' }}>
            Order naturally — powered by FastAPI &amp; MCP Streamable HTTP tools
          </p>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
          {import.meta.env.DEV && (
            <button
              type="button"
              className="btn-secondary"
              style={{ padding: '6px 10px', fontSize: '0.76rem' }}
              onClick={() => setShowToolDebug((v) => !v)}
            >
              {showToolDebug ? 'Hide Debug' : 'Tool Debug'}
            </button>
          )}
          {cart.item_count > 0 && (
            <Link
              to="/cart"
              className="btn-secondary"
              style={{ textDecoration: 'none', whiteSpace: 'nowrap', flexShrink: 0 }}
            >
              Cart: {cart.item_count} · {formatINR(cart.total_amount)}
            </Link>
          )}
        </div>
      </div>

      <div className="chat-messages">
        <div className="chat-inner">
          {health.backendOnline === false && (
            <div className="alert error" role="alert">
              Backend server is unreachable. Start FastAPI on port 8000 to chat, browse menus, or place orders.
            </div>
          )}

          {health.backendOnline && (!health.llmConfigured || !health.mcpConnected) && (
            <div className="alert warning" role="status">
              <div>
                {!health.llmConfigured && (
                  <div>
                    <strong>AI Provider Not Configured:</strong> {health.llmError || 'Set LLM_API_KEY and LLM_MODEL in .env.'}
                  </div>
                )}
                {!health.mcpConnected && (
                  <div>
                    <strong>MCP Server Unavailable:</strong> {health.mcpError || 'Start mcp_server on port 8001.'}
                  </div>
                )}
              </div>
            </div>
          )}

          {messages.length === 0 && (
            <section className="welcome-card">
              <h2>Welcome to Twiggy Genie</h2>
              <p>
                Ask me to discover restaurants, filter vegetarian dishes, check prices, manage your cart,
                place orders with confirmation, or track existing orders.
              </p>
              <div className="prompt-chips" aria-label="Suggested prompts">
                {SUGGESTED_PROMPTS.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    className="prompt-chip"
                    disabled={isSendingChat}
                    onClick={() => sendMessage(prompt)}
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </section>
          )}

          {messages.map((msg) => (
            <ChatMessage
              key={msg.id}
              message={msg}
              activePendingToken={activePendingToken}
              chatBusy={isSendingChat}
              confirmBusy={isConfirmingOrder}
              onAskForMenu={handleAskForMenu}
              onAskGenieAdd={handleAskGenieAdd}
              onDirectAdd={addItemDirectly}
              showToolDebug={showToolDebug}
              onConfirmOrder={(deliveryAddress) =>
                confirmOrder({ confirm: true, deliveryAddress })
              }
              onCancelOrder={() => confirmOrder({ confirm: false })}
            />
          ))}

          {pendingConfirmation && !lastMsgHasActiveCard && (
            <OrderConfirmationCard
              pendingOrder={pendingConfirmation.pendingOrder}
              isActivePending={true}
              busy={isConfirmingOrder}
              onConfirm={(deliveryAddress) =>
                confirmOrder({ confirm: true, deliveryAddress })
              }
              onCancel={() => confirmOrder({ confirm: false })}
            />
          )}

          {isSendingChat && (
            <div className="message-row assistant" aria-live="polite">
              <span className="message-meta">Twiggy Genie</span>
              <div className="typing-indicator">Thinking &amp; running MCP tools...</div>
            </div>
          )}

          {chatError && (
            <div className="alert error" role="alert">
              <span>{chatError}</span>
              <button
                type="button"
                className="btn-secondary"
                style={{ padding: '2px 8px', fontSize: '0.76rem' }}
                onClick={() => setChatError(null)}
              >
                Dismiss
              </button>
            </div>
          )}

          <div ref={bottomRef} />
        </div>
      </div>

      <div className="chat-composer-wrap">
        <form className="chat-composer" onSubmit={handleSubmit}>
          <textarea
            id="genie-chat-input"
            name="message"
            className="chat-input"
            rows={1}
            placeholder="Ask Genie for dishes, menus, or orders..."
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
            disabled={isSendingChat}
            aria-label="Message Twiggy Genie"
          />
          <button
            type="submit"
            className="btn-primary"
            disabled={isSendingChat || !input.trim()}
          >
            <SendIcon size={16} />
            {isSendingChat ? 'Sending...' : 'Send'}
          </button>
        </form>
      </div>
    </div>
  );
}
