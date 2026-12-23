import React, { useEffect } from 'react';
import { NavLink, useNavigate } from 'react-router-dom';
import { useApp } from '../context/AppContext';
import {
  CartIcon,
  ChatIcon,
  CloseIcon,
  GenieLogoIcon,
  PlusIcon,
  ReceiptIcon,
  StoreIcon,
  UserIcon,
} from './Icons';

export function Sidebar({ isOpen, onClose }) {
  const navigate = useNavigate();

  useEffect(() => {
    if (!isOpen) return undefined;
    const handleKeyDown = (e) => {
      if (e.key === 'Escape') {
        onClose?.();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, onClose]);
  const {
    userId,
    authUser,
    sessionId,
    recentSessions,
    cart,
    orders,
    health,
    refreshHealth,
    startNewChat,
    loadSession,
  } = useApp();

  const handleNewChat = () => {
    startNewChat();
    navigate('/');
    onClose?.();
  };

  const handleSelectRecent = async (targetId) => {
    await loadSession(targetId);
    navigate('/');
    onClose?.();
  };

  const statusClass =
    health.backendOnline === false
      ? 'offline'
      : health.status === 'ok'
        ? 'ok'
        : 'degraded';

  const statusLabel =
    health.backendOnline === false
      ? 'Backend Offline'
      : health.status === 'ok'
        ? 'AI & MCP Ready'
        : 'Degraded';

  return (
    <>
      <div
        className={`sidebar-backdrop ${isOpen ? 'open' : ''}`}
        onClick={onClose}
        aria-hidden="true"
      />
      <aside className={`sidebar ${isOpen ? 'open' : ''}`} aria-label="Main navigation">
        <div className="sidebar-top">
          <div className="brand-row">
            <NavLink to="/" className="brand-lockup" onClick={onClose}>
              <GenieLogoIcon size={30} />
              <div>
                <span className="brand-title">Twiggy Genie</span>
                <span className="brand-subtitle">MCP Food Ordering</span>
              </div>
            </NavLink>
            <button
              type="button"
              className="icon-btn sidebar-close-btn"
              aria-label="Close navigation menu"
              onClick={onClose}
            >
              <CloseIcon size={18} />
            </button>
          </div>

          <button type="button" className="btn-new-chat" onClick={handleNewChat}>
            <PlusIcon size={16} />
            New Chat
          </button>

          <nav>
            <div className="nav-section-label">Explore</div>
            <div className="nav-list">
              <NavLink
                to="/"
                end
                className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
                onClick={onClose}
              >
                <span className="nav-item-left">
                  <ChatIcon size={17} />
                  Genie Chat
                </span>
              </NavLink>

              <NavLink
                to="/restaurants"
                className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
                onClick={onClose}
              >
                <span className="nav-item-left">
                  <StoreIcon size={17} />
                  Discover Restaurants
                </span>
              </NavLink>

              <NavLink
                to="/cart"
                className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
                onClick={onClose}
              >
                <span className="nav-item-left">
                  <CartIcon size={17} />
                  Cart
                </span>
                {cart.item_count > 0 && (
                  <span className="nav-badge">{cart.item_count}</span>
                )}
              </NavLink>

              <NavLink
                to="/orders"
                className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
                onClick={onClose}
              >
                <span className="nav-item-left">
                  <ReceiptIcon size={17} />
                  My Orders
                </span>
                {orders.length > 0 && (
                  <span className="nav-badge">{orders.length}</span>
                )}
              </NavLink>

              {authUser ? (
                <NavLink
                  to="/account"
                  className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
                  onClick={onClose}
                >
                  <span className="nav-item-left">
                    <UserIcon size={17} />
                    Profile
                  </span>
                </NavLink>
              ) : (
                <>
                  <NavLink
                    to="/login"
                    className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
                    onClick={onClose}
                  >
                    <span className="nav-item-left">
                      <UserIcon size={17} />
                      Sign In
                    </span>
                  </NavLink>
                  <NavLink
                    to="/account?mode=register"
                    className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
                    onClick={onClose}
                  >
                    <span className="nav-item-left">
                      <UserIcon size={17} />
                      Account
                    </span>
                  </NavLink>
                </>
              )}
            </div>
          </nav>

          {recentSessions.length > 0 && (
            <div>
              <div className="nav-section-label">Recent Conversations</div>
              <div className="recent-list">
                {recentSessions.map((item) => (
                  <button
                    key={item.sessionId}
                    type="button"
                    className={`recent-btn ${item.sessionId === sessionId ? 'active' : ''}`}
                    onClick={() => handleSelectRecent(item.sessionId)}
                    title={item.title}
                  >
                    {item.title}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="status-card" aria-label="Service connection status">
          <div className="status-row">
            <span className={`status-pill ${statusClass}`}>
              <span className="status-dot" />
              {statusLabel}
            </span>
            <button
              type="button"
              className="btn-secondary"
              style={{ padding: '3px 8px', fontSize: '0.72rem' }}
              onClick={refreshHealth}
            >
              Check
            </button>
          </div>
          <div className="status-meta">
            <div>
              LLM: {health.llmConfigured ? `${health.llmProvider} (${health.llmModel})` : 'Not configured'}
            </div>
            <div>
              MCP: {health.mcpConnected ? `Connected (${health.discoveredTools.length} tools)` : 'Disconnected'}
            </div>
            <div style={{ marginTop: 4, opacity: 0.85 }} title={authUser ? 'Authenticated user' : 'Prototype browser session ID'}>
              {authUser ? (
                <>Signed in: <code>{authUser.email || authUser.user_id}</code></>
              ) : (
                <>Session User: <code>{userId}</code></>
              )}
            </div>
          </div>
        </div>
      </aside>
    </>
  );
}
