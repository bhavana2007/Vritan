import { useState, useCallback, useEffect } from 'react';
import { notificationsApi } from '../api/notifications';
import { useAuth } from '../hooks/useAuth';

import { NotificationContext } from './notifications';

function dedupeNotifications(list) {
  const seen = new Set();
  return list.filter((item) => {
    if (!item) return false;
    const key = item.event_key || item.id;
    if (key != null) {
      if (seen.has(key)) return false;
      seen.add(key);
    }
    return true;
  });
}

export function NotificationProvider({ children }) {
  const { token } = useAuth();
  const [notifications, setNotifications] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [hasFetched, setHasFetched] = useState(false);

  const unreadCount = notifications.filter(n => n && !n.is_read).length;

  const fetchNotifications = useCallback(async (force = false) => {
    if (!token) return;
    if (hasFetched && !force) return;

    try {
      setLoading(true);
      setError(null);
      const data = await notificationsApi.getNotifications();
      const list = dedupeNotifications(Array.isArray(data) ? data : []);
      setNotifications(list);
      setHasFetched(true);
    } catch (err) {
      console.error("Failed to fetch notifications inside context:", err);
      setNotifications([]);
      setError(err instanceof Error ? err.message : 'Could not load notifications');
    } finally {
      setLoading(false);
    }
  }, [token, hasFetched]);

  // Eagerly fetch notifications on login so count and list stay synchronized
  useEffect(() => {
    if (!token) return;
    fetchNotifications(true);
  }, [token, fetchNotifications]);

  const markAsRead = async (id) => {
    try {
      await notificationsApi.markAsRead(id);
      setNotifications(prev => (Array.isArray(prev) ? prev.map(n => n.id === id ? { ...n, is_read: true } : n) : []));
    } catch (err) {
      console.error("Failed to mark as read", err);
    }
  };

  const markAllAsRead = async () => {
    try {
      await notificationsApi.markAllAsRead();
      setNotifications(prev => (Array.isArray(prev) ? prev.map(n => ({ ...n, is_read: true })) : []));
    } catch (err) {
      console.error("Failed to mark all as read", err);
    }
  };

  const value = {
    notifications,
    unreadCount,
    loading,
    error,
    fetchNotifications,
    markAsRead,
    markAllAsRead
  };

  return (
    <NotificationContext.Provider value={value}>
      {children}
    </NotificationContext.Provider>
  );
}
