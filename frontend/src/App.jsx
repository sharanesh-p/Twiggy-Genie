import React, { useState } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { GenieLogoIcon, MenuHamburgerIcon } from './components/Icons';
import { ProfileAvatarControl } from './components/ProfileAvatarControl';
import { Sidebar } from './components/Sidebar';
import { AppProvider } from './context/AppContext';
import { AccountPage } from './pages/AccountPage';
import { CartPage } from './pages/CartPage';
import { ChatPage } from './pages/ChatPage';
import { LoginPage } from './pages/LoginPage';
import { OnboardingPage } from './pages/OnboardingPage';
import { OrdersPage } from './pages/OrdersPage';
import { RestaurantsPage } from './pages/RestaurantsPage';
import { SignupPage } from './pages/SignupPage';

function MainAppLayout() {
  const [sidebarOpen, setSidebarOpen] = useState(false);

  return (
    <div className="app-shell">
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

        <Routes>
          <Route path="/" element={<ChatPage />} />
          <Route path="/restaurants" element={<RestaurantsPage />} />
          <Route path="/cart" element={<CartPage />} />
          <Route path="/orders" element={<OrdersPage />} />
          <Route path="/account" element={<AccountPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </div>
    </div>
  );
}

export function AppShell() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/signup" element={<SignupPage />} />
      <Route path="/onboarding" element={<Navigate to="/onboarding/personal" replace />} />
      <Route path="/onboarding/:step" element={<OnboardingPage />} />
      <Route path="/*" element={<MainAppLayout />} />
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
