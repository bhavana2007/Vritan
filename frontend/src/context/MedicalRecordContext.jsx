import { useState, useCallback, useRef, useEffect } from 'react';
import { recordsApi } from '../api/records';
import { useAuth } from '../hooks/useAuth';
import { MedicalRecordContext } from './medicalRecords';

export function MedicalRecordProvider({ children }) {
  const { token, activeProfileId } = useAuth();
  const [records, setRecords] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const request = useRef(null);

  useEffect(() => () => request.current?.abort(), [token, activeProfileId]);

  const normalizeRecord = useCallback((record) => {
    if (!record) return null;

    let structured = {};
    if (record.ai_structured_data) {
      if (typeof record.ai_structured_data === "object") {
        structured = record.ai_structured_data;
      } else if (typeof record.ai_structured_data === "string") {
        try {
          structured = JSON.parse(record.ai_structured_data) || {};
        } catch {
          structured = {};
        }
      }
    }

    let medicines = [];
    if (record.detected_medicines) {
      if (Array.isArray(record.detected_medicines)) {
        medicines = record.detected_medicines;
      } else if (typeof record.detected_medicines === "string") {
        try {
          medicines = JSON.parse(record.detected_medicines);
          if (!Array.isArray(medicines)) {
            medicines = [];
          }
        } catch {
          medicines = [];
        }
      }
    }

    let conditions = [];
    if (record.probable_conditions) {
      if (Array.isArray(record.probable_conditions)) {
        conditions = record.probable_conditions;
      } else if (typeof record.probable_conditions === "string") {
        try {
          conditions = JSON.parse(record.probable_conditions);
          if (!Array.isArray(conditions)) {
            conditions = [];
          }
        } catch {
          conditions = [];
        }
      }
    }

    return {
      ...record,
      ai_structured_data: structured,
      detected_medicines: medicines,
      probable_conditions: conditions,
      uploaded_at: record.uploaded_at || new Date().toISOString()
    };
  }, []);

  const fetchRecords = useCallback(async (force = false, search = "") => {
    if (!token) return;
    if (!force && request.current && !request.current.signal.aborted) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;

    try {
      setLoading(true);
      setError(null);
      const data = await recordsApi.getRecords(search, controller.signal, activeProfileId);
      if (controller.signal.aborted) return;
      const rawRecords = Array.isArray(data) ? data : [];
      const normalized = rawRecords.map(r => normalizeRecord(r)).filter(Boolean);
      setRecords(normalized);
    } catch (err) {
      if (!controller.signal.aborted) setError(err instanceof Error ? err.message : 'Could not load medical records');
    } finally {
      if (request.current === controller) {
        request.current = null;
        setLoading(false);
      }
    }
  }, [token, activeProfileId, normalizeRecord]);

  const addRecord = (record) => {
    if (!record) return;
    const normalized = normalizeRecord(record);
    if (normalized) {
      request.current?.abort();
      setRecords(prev => [normalized, ...prev.filter(existing => existing.id !== normalized.id)]);
    }
  };

  const removeRecord = (id) => {
    setRecords(prev => prev.filter(r => r.id !== id));
  };

  const value = {
    records,
    loading,
    error,
    fetchRecords,
    addRecord,
    removeRecord
  };

  return (
    <MedicalRecordContext.Provider value={value}>
      {children}
    </MedicalRecordContext.Provider>
  );
}

