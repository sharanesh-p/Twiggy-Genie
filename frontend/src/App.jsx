import React, { useState } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { GenieLogoIcon, MenuHamburgerIcon } from './components/Icons';
import { Sidebar } from './components/Sidebar';
import { AppProvider } from './context/AppContext';
import { AccountPage } from './pages/AccountPage';
import { CartPage } from './pages/CartPage';
import { ChatPage } from './pages/ChatPage';
import { OrdersPage } from './pages/OrdersPage';
import { RestaurantsPage } from './pages/RestaurantsPage';

export function AppShell() {
  const [sidebarOpen, setSidebarOpen] = useState(false);

  return (
    <div className="app-shell">
      <Sidebar isOpen={sidebarOpen} onClose={() => setSidebarOpen(false)} />

      <div className="main-area">
        <header className="mobile-topbar">
          <button
            type="button"
            className="icon-btn"
            aria-label="Open navigation menu"
            onClick={() => setSidebarOpen(true)}
          >
            <MenuHamburgerIcon size={20} />
          </button>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontWeight: 800 }}>
            <GenieLogoIcon size={24} />
            <span>Twiggy Genie</span>
          </div>
          <div style={{ width: 34 }} />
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

export default function App() {
  return (
    <BrowserRouter>
      <AppProvider>
        <AppShell />
      </AppProvider>
    </BrowserRouter>
  );
}
