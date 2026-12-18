import { useState, useCallback } from 'react';
import { appointmentsApi } from '../api/appointments';
import { useAuth } from '../hooks/useAuth';

import { AppointmentContext } from './appointments';

export function AppointmentProvider({ children }) {
  const { token } = useAuth();
  const [appointments, setAppointments] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [hasFetched, setHasFetched] = useState(false);

  const fetchAppointments = useCallback(async (force = false) => {
    if (!token) return;
    if (hasFetched && !force) return;

    try {
      setLoading(true);
      setError(null);
      const data = await appointmentsApi.getAppointments();
      setAppointments(Array.isArray(data) ? data : []);
      setHasFetched(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load appointments');
    } finally {
      setLoading(false);
    }
  }, [token, hasFetched]);

  const value = {
    appointments,
    loading,
    error,
    fetchAppointments
  };

  return (
    <AppointmentContext.Provider value={value}>
      {children}
    </AppointmentContext.Provider>
  );
}
