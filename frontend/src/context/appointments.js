import { createContext, useContext } from 'react';

export const AppointmentContext = createContext(null);

export function useAppointments() {
  const context = useContext(AppointmentContext);
  if (!context) throw new Error("useAppointments must be used within AppointmentProvider");
  return context;
}
