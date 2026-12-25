import React, { useState } from 'react';
import { BrowserRouter, Navigate, Route, Routes, useLocation } from 'react-router-dom';
import { AllergyWarningModal } from './components/AllergyWarningModal';
import { GenieLogoIcon, MenuHamburgerIcon } from './components/Icons';
import { ProfileAvatarControl } from './components/ProfileAvatarControl';
import { Sidebar } from './components/Sidebar';
import { AppProvider, useApp } from './context/AppContext';
import { AccountPage } from './pages/AccountPage';
import { CartPage } from './pages/CartPage';
import { ChatPage } from './pages/ChatPage';
import { LoginPage } from './pages/LoginPage';
import { OnboardingPage } from './pages/OnboardingPage';
import { OrdersPage } from './pages/OrdersPage';
import { RestaurantsPage } from './pages/RestaurantsPage';
import { SignupPage } from './pages/SignupPage';
import { getOnboardingPathForUser } from './utils/authRedirect';

function AuthLoadingScreen() {
  return (
    <main className="auth-standalone-shell" aria-label="Loading Twiggy Genie">
      <section className="auth-standalone-card" style={{ textAlign: 'center' }}>
        <div style={{ display: 'inline-flex', marginBottom: 12 }}>
          <GenieLogoIcon size={40} />
        </div>
        <p style={{ margin: 0, color: 'var(--text-secondary)' }}>Loading your Twiggy Genie experience...</p>
      </section>
    </main>
  );
}

function RootEntryRoute() {
  const { authUser, authInitialized } = useApp();

  if (!authInitialized) {
    return <AuthLoadingScreen />;
  }
  if (!authUser) {
    return <LoginPage />;
  }
  if (!authUser.onboarding_completed) {
    return <Navigate to={getOnboardingPathForUser(authUser)} replace />;
  }
  return <Navigate to="/restaurants" replace />;
}

function RequireOnboardedApp({ children }) {
  const { authUser, authInitialized } = useApp();
  const location = useLocation();

  if (!authInitialized) {
    return <AuthLoadingScreen />;
  }
  if (!authUser) {
    const requested = `${location.pathname}${location.search}${location.hash}`;
    const state =
      requested && requested !== '/' && location.pathname !== '/account'
        ? { from: requested }
        : undefined;
    return <Navigate to="/login" replace state={state} />;
  }
  if (!authUser.onboarding_completed) {
    return <Navigate to={getOnboardingPathForUser(authUser)} replace />;
  }
  return children;
}

function MainAppLayout() {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const {
    pendingAllergyWarning,
    allergyBusy,
    acknowledgeAllergyWarning,
    declineAllergyWarning,
  } = useApp();

  return (
    <div className="app-shell">
      <a href="#main-content" className="skip-link">
        Skip to main content
      </a>
      <Sidebar isOpen={sidebarOpen} onClose={() => setSidebarOpen(false)} />

      <div className="main-area">
        <header className="app-topbar">
          <div className="app-topbar-left">
            <button
              type="button"
              className="icon-btn mobile-menu-trigger"
              aria-label="Open navigation menu"
              onClick={() => setSidebarOpen(true)}
            >
              <MenuHamburgerIcon size={20} />
            </button>
            <div className="mobile-brand-lockup">
              <GenieLogoIcon size={24} />
              <span>Twiggy Genie</span>
            </div>
          </div>
          <div className="app-topbar-right">
            <ProfileAvatarControl />
          </div>
        </header>

        <main id="main-content" className="main-content" tabIndex={-1}>
          <Routes>
            <Route path="/restaurants" element={<RestaurantsPage />} />
            <Route path="/chat" element={<ChatPage />} />
            <Route path="/cart" element={<CartPage />} />
            <Route path="/orders" element={<OrdersPage />} />
            <Route path="/account" element={<AccountPage />} />
            <Route path="*" element={<Navigate to="/restaurants" replace />} />
          </Routes>
        </main>
      </div>
      <AllergyWarningModal
        warning={pendingAllergyWarning}
        busy={allergyBusy}
        onConfirm={acknowledgeAllergyWarning}
        onDecline={declineAllergyWarning}
      />
    </div>
  );
}

export function AppShell() {
  return (
    <Routes>
      <Route path="/" element={<RootEntryRoute />} />
      <Route path="/login" element={<LoginPage />} />
      <Route path="/signup" element={<SignupPage />} />
      <Route path="/onboarding" element={<Navigate to="/onboarding/personal" replace />} />
      <Route path="/onboarding/:step" element={<OnboardingPage />} />
      <Route
        path="/*"
        element={(
          <RequireOnboardedApp>
            <MainAppLayout />
          </RequireOnboardedApp>
        )}
      />
    </Routes>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AppProvider>
        <AppShell />
      </AppProvider>
    </BrowserRouter>
  );
}
