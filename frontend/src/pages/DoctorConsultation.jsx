import { useCallback, useState, useEffect, useRef } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { apiClient } from '../api/client';
import { ConsultationDiagnostics } from '../components/DiagnosticOrders';

const DoctorConsultation = () => {
    const { appointmentUid } = useParams();
    const navigate = useNavigate();
    
    // State
    const [isLoading, setIsLoading] = useState(true);
    const [appointment, setAppointment] = useState(null);
    const [patient, setPatient] = useState(null);
    const [records, setRecords] = useState([]);
    const [accessRequest, setAccessRequest] = useState(null);
    const refreshState = useRef({ id: 0 });
    
    // Clinical Notes & Structured Surveillance Report Fields
    const [chiefComplaint, setChiefComplaint] = useState("");
    const [diagnosis, setDiagnosis] = useState("");
    const [preliminaryDiagnosis, setPreliminaryDiagnosis] = useState("");
    const [differentialDiagnosis, setDifferentialDiagnosis] = useState("");
    const [clinicalNotes, setClinicalNotes] = useState("");
    const [investigations, setInvestigations] = useState("");
    const [labFindings, setLabFindings] = useState("");
    const [followUpNotes, setFollowUpNotes] = useState("");
    const [clinicalOutcome, setClinicalOutcome] = useState("Under Treatment");
    const [severity, setSeverity] = useState("");
    const [onsetDate, setOnsetDate] = useState("");
    const [exposureState, setExposureState] = useState("");
    const [exposureDistrict, setExposureDistrict] = useState("");
    const [exposureVerified, setExposureVerified] = useState(false);
    const [reportRevision, setReportRevision] = useState(0);
    const [changeReason, setChangeReason] = useState("");
    const [savingReport, setSavingReport] = useState(false);
    const [reportMessage, setReportMessage] = useState("");
    const [showStructuredDetails, setShowStructuredDetails] = useState(false);
    
    // AI Summary
    const [aiPrompt, setAiPrompt] = useState("");
    const [aiSummary, setAiSummary] = useState(null);
    const [isGeneratingAi, setIsGeneratingAi] = useState(false);
    const [aiSources, setAiSources] = useState([]);
    
    // Document Viewer
    const [viewingFile, setViewingFile] = useState(null);
    const accessVersion = useRef(0);

    const clearPatientData = useCallback((consent) => {
        setAccessRequest(consent);
        setPatient(null);
        setRecords([]);
        accessVersion.current++;
        setViewingFile(null);
        setAiSummary(null);
        setAiSources([]);
    }, []);

    const fetchContext = useCallback(async () => {
        const refresh = refreshState.current;
        const requestId = ++refresh.id;
        try {
            const aptData = await apiClient.get('/api/v1/appointments/my-appointments');
            const currentApt = aptData.find(a => a.appointment_uid === appointmentUid || String(a.id) === appointmentUid);
            if (requestId !== refresh.id) return;
            setAppointment(currentApt || null);

            const uid = currentApt?.patient_uid;
            const consent = uid
                ? await apiClient.get(`/doctor/patient/${encodeURIComponent(uid)}/access-status`)
                : null;
            if (requestId !== refresh.id) return;
            if (consent?.status !== 'approved') {
                clearPatientData(consent);
                return;
            }

            const patientPath = `/doctor/patient/${currentApt.patient_id}`;
            const [patientData, recordsData] = await Promise.all([
                apiClient.get(`${patientPath}/full-record`),
                apiClient.get(`${patientPath}/medical-records`),
            ]);
            if (requestId !== refresh.id) return;
            setPatient(patientData);
            setRecords(recordsData);
            setAccessRequest(consent);
        } catch (err) {
            if (requestId !== refresh.id) return;
            clearPatientData(null);
            console.error("Failed to fetch context", err);
        } finally {
            if (requestId === refresh.id) setIsLoading(false);
        }
    }, [appointmentUid, clearPatientData]);

    useEffect(() => {
        let active = true;
        apiClient.get(`/api/v1/appointments/${appointmentUid}/consultation-report`)
            .then((rep) => {
                if (!active || !rep?.exists) return;
                setChiefComplaint(rep.chief_complaints || "");
                setDiagnosis(rep.final_diagnosis || "");
                setPreliminaryDiagnosis(rep.preliminary_diagnosis || "");
                setDifferentialDiagnosis(rep.differential_diagnosis || "");
                setClinicalNotes(rep.clinical_description || "");
                setInvestigations(rep.prescribed_investigations || "");
                setLabFindings(rep.laboratory_findings || "");
                setFollowUpNotes(rep.follow_up_recommendations || "");
                setClinicalOutcome(rep.clinical_outcome || "Under Treatment");
                setSeverity(rep.severity || "");
                setOnsetDate(rep.disease_onset_date || "");
                setReportRevision(rep.revision_number || 0);
                if (rep.probable_exposure_location) {
                    try {
                        const exp = typeof rep.probable_exposure_location === "string"
                            ? JSON.parse(rep.probable_exposure_location)
                            : rep.probable_exposure_location;
                        setExposureState(exp?.state || "");
                        setExposureDistrict(exp?.district || "");
                        setExposureVerified(Boolean(exp?.verified));
                    } catch {
                        // Ignore unparseable exposure payload
                    }
                }
            })
            .catch(() => {});
        return () => { active = false; };
    }, [appointmentUid]);

    useEffect(() => {
        const refresh = refreshState.current;
        setIsLoading(true);
        clearPatientData(null);
        fetchContext();
        const interval = setInterval(fetchContext, 5000);
        return () => {
            clearInterval(interval);
            refresh.id++;
        };
    }, [clearPatientData, fetchContext]);

    useEffect(() => {
        const url = viewingFile?.url;
        return () => { if (url) URL.revokeObjectURL(url); };
    }, [viewingFile]);

    const viewDocument = async (record) => {
        const version = accessVersion.current;
        try {
            const blob = await apiClient.downloadFile(record.file_url);
            if (accessVersion.current === version) {
                setViewingFile({ url: URL.createObjectURL(blob), type: blob.type });
            }
        } catch (error) {
            if (error.status === 403) fetchContext();
            else alert(error.message || 'Unable to open document.');
        }
    };

    // Actions
    const handleRequestAccess = async () => {
        if (!appointment?.patient_id) return;
        try {
            // The backend returns the canonical patient_uid on the appointment object
            const patientUid = appointment?.patient_uid;
            if (!patientUid) {
                alert("Cannot determine patient UID to request access.");
                return;
            }
            const res = await apiClient.post(`/doctor/request-access/${patientUid}`);
            fetchContext();
            if (res && res.message) {
                alert(res.message);
            } else {
                alert("Access request sent.");
            }
        } catch (error) {
            alert(error.message || "Failed to send access request.");
        }
    };

    const handleGenerateAiSummary = async () => {
        if (!aiPrompt.trim() || !appointment?.patient_id) return;
        const version = accessVersion.current;
        setIsGeneratingAi(true);
        try {
            const res = await apiClient.post(`/doctor/patient/${appointment.patient_id}/ai-summary`, {
                prompt: aiPrompt
            });
            if (accessVersion.current !== version) return;
            setAiSummary(res.summary);
            setAiSources(res.sources || []);
        } catch (error) {
            alert(error.response?.data?.detail || "Failed to generate AI summary.");
        } finally {
            setIsGeneratingAi(false);
        }
    };

    const buildReportPayload = () => ({
        chief_complaints: chiefComplaint || undefined,
        final_diagnosis: diagnosis || undefined,
        preliminary_diagnosis: preliminaryDiagnosis || undefined,
        differential_diagnosis: differentialDiagnosis || undefined,
        clinical_description: clinicalNotes || undefined,
        prescribed_investigations: investigations || undefined,
        laboratory_findings: labFindings || undefined,
        follow_up_recommendations: followUpNotes || undefined,
        clinical_outcome: clinicalOutcome || "Under Treatment",
        severity: severity || undefined,
        disease_onset_date: onsetDate || undefined,
        probable_exposure_location: exposureVerified && exposureState
            ? { state: exposureState, district: exposureDistrict || undefined, verified: true }
            : undefined,
        change_reason: changeReason || undefined,
    });

    const handleSaveClinicalReport = async () => {
        setSavingReport(true);
        setReportMessage("");
        try {
            const updated = await apiClient.put(
                `/api/v1/appointments/${appointmentUid}/consultation-report`,
                buildReportPayload()
            );
            setReportRevision(updated?.revision_number || reportRevision + 1);
            setChangeReason("");
            setReportMessage(
                updated?.is_finalized
                    ? "Clinical report revision saved & surveillance updated."
                    : "Clinical draft saved."
            );
        } catch (error) {
            console.error("Failed to save clinical report:", error);
            alert(error instanceof Error ? error.message : "Failed to save clinical report.");
        } finally {
            setSavingReport(false);
        }
    };

    const handleCompleteConsultation = async () => {
        try {
            // Save consultation details to localStorage / state for Prescription Builder to pick up
            const consultationData = {
                appointmentUid,
                chief_complaint: chiefComplaint,
                diagnosis,
                clinical_notes: clinicalNotes
            };
            localStorage.setItem(`consultation_${appointmentUid}`, JSON.stringify(consultationData));

            // Call complete endpoint with full structured report payload (non-blocking surveillance trigger)
            await apiClient.put(`/api/v1/appointments/${appointmentUid}/complete`, buildReportPayload());
            
            // Navigate to prescription builder (we assume it exists and handles persistence)
            navigate(`/doctor/prescription-builder/${appointmentUid}`);
        } catch (error) {
            console.error("Failed to complete:", error);
            alert("Failed to complete consultation.");
        }
    };

    if (isLoading) return <div className="p-10 text-center">Loading consultation workspace...</div>;
    if (!appointment) return <div className="p-10 text-center text-red-500">Appointment not found.</div>;

    const hasAccess = accessRequest?.status === 'approved';

    return (
        <div className="flex flex-col h-screen bg-slate-50 font-sans overflow-hidden">
            <header className="bg-white border-b px-6 py-3 flex justify-between items-center shadow-sm z-20">
                <div className="flex items-center gap-4">
                    <button onClick={() => navigate('/doctor/appointments')} className="text-slate-500 hover:text-slate-800 transition-colors font-medium">
                        ← Back to Queue
                    </button>
                    <div className="h-4 w-px bg-slate-300"></div>
                    <span className="font-mono text-sm font-bold text-slate-600 bg-slate-100 px-3 py-1 rounded-md">
                        {appointment.token || `APT-${appointmentUid}`}
                    </span>
                    <span className="text-emerald-600 font-bold text-sm bg-emerald-50 px-2 py-1 rounded-md border border-emerald-100">
                        {appointment.status}
                    </span>
                </div>
            </header>

            <main className="flex-1 p-4 flex gap-4 overflow-hidden">
                {/* Left Panel: Clinical Notes */}
                <div className="w-1/2 flex flex-col bg-white rounded-2xl shadow-sm border p-6 overflow-y-auto">
                    
                    {/* Patient Snapshot */}
                    <div className="bg-slate-50 rounded-xl border p-4 mb-6 flex justify-between items-center">
                        <div className="flex items-center gap-4">
                            <div className="w-12 h-12 rounded-full bg-emerald-100 text-emerald-600 font-bold text-xl flex items-center justify-center">
                                {patient ? patient.full_name.charAt(0) : appointment.patient_name?.charAt(0) || 'P'}
                            </div>
                            <div>
                                <h2 className="text-xl font-bold text-slate-800">{patient?.full_name || appointment.patient_name || 'Unknown'}</h2>
                                <p className="text-sm text-slate-500 font-medium">
                                    UHID: <span className="font-bold">{appointment.patient_uid || patient?.patient_uid || 'N/A'}</span> • {patient ? `${patient.gender || 'N/A'} • ${patient.blood_group || 'N/A'}` : 'Demographics not available'}
                                </p>
                            </div>
                        </div>
                    </div>

                    <div className="flex-1 flex flex-col justify-between">
                        <div>
                            <div className="mb-5">
                                <label className="block text-sm font-bold text-slate-800 mb-2">Chief Complaint & HPI</label>
                                <textarea 
                                    value={chiefComplaint}
                                    onChange={(e) => setChiefComplaint(e.target.value)}
                                    className="w-full border border-slate-300 rounded-xl p-3 text-sm focus:ring-2 focus:ring-emerald-500 outline-none h-20"
                                    placeholder="Enter chief complaint..."
                                ></textarea>
                            </div>

                            <div className="mb-5">
                                <label className="block text-sm font-bold text-slate-800 mb-2">Clinical Examination & Diagnosis</label>
                                <input 
                                    type="text"
                                    value={diagnosis}
                                    onChange={(e) => setDiagnosis(e.target.value)}
                                    className="w-full border border-slate-300 rounded-xl p-3 text-sm font-semibold focus:ring-2 focus:ring-emerald-500 outline-none mb-3"
                                    placeholder="Primary diagnosis..."
                                />
                                <textarea 
                                    value={clinicalNotes}
                                    onChange={(e) => setClinicalNotes(e.target.value)}
                                    className="w-full border border-slate-300 rounded-xl p-3 text-sm focus:ring-2 focus:ring-emerald-500 outline-none h-24"
                                    placeholder="Examination notes, vitals..."
                                ></textarea>
                            </div>

                            <div className="mb-4 border border-slate-200 rounded-xl bg-slate-50/70">
                                <button
                                    type="button"
                                    onClick={() => setShowStructuredDetails(!showStructuredDetails)}
                                    className="w-full px-4 py-2.5 flex items-center justify-between text-xs font-bold text-slate-700 hover:text-slate-900"
                                >
                                    <span>
                                        Structured Clinical &amp; Outcome Details (Optional — auto-syncs Surveillance)
                                        {reportRevision > 0 ? ` · Rev ${reportRevision}` : ""}
                                    </span>
                                    <span>{showStructuredDetails ? "▲ Hide" : "▼ Expand"}</span>
                                </button>
                                {showStructuredDetails && (
                                    <div className="px-4 pb-4 pt-2 border-t border-slate-200 grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
                                        <div>
                                            <label className="block font-semibold text-slate-600 mb-1">Preliminary / Suspected Diagnosis</label>
                                            <input type="text" value={preliminaryDiagnosis} onChange={(e) => setPreliminaryDiagnosis(e.target.value)} className="w-full border border-slate-300 rounded-lg px-2.5 py-2 bg-white" placeholder="e.g., Acute febrile illness" />
                                        </div>
                                        <div>
                                            <label className="block font-semibold text-slate-600 mb-1">Differential Diagnosis</label>
                                            <input type="text" value={differentialDiagnosis} onChange={(e) => setDifferentialDiagnosis(e.target.value)} className="w-full border border-slate-300 rounded-lg px-2.5 py-2 bg-white" placeholder="e.g., Dengue, Malaria" />
                                        </div>
                                        <div>
                                            <label className="block font-semibold text-slate-600 mb-1">Prescribed Investigations</label>
                                            <input type="text" value={investigations} onChange={(e) => setInvestigations(e.target.value)} className="w-full border border-slate-300 rounded-lg px-2.5 py-2 bg-white" placeholder="e.g., RT-PCR panel, CBC" />
                                        </div>
                                        <div>
                                            <label className="block font-semibold text-slate-600 mb-1">Laboratory Findings</label>
                                            <input type="text" value={labFindings} onChange={(e) => setLabFindings(e.target.value)} className="w-full border border-slate-300 rounded-lg px-2.5 py-2 bg-white" placeholder="e.g., IgM ELISA positive" />
                                        </div>
                                        <div>
                                            <label className="block font-semibold text-slate-600 mb-1">Clinical Outcome</label>
                                            <select value={clinicalOutcome} onChange={(e) => setClinicalOutcome(e.target.value)} className="w-full border border-slate-300 rounded-lg px-2.5 py-2 bg-white">
                                                <option value="Under Treatment">Under Treatment</option>
                                                <option value="Hospitalized">Hospitalized</option>
                                                <option value="ICU">ICU</option>
                                                <option value="Recovered">Recovered</option>
                                                <option value="Referred">Referred</option>
                                                <option value="Deceased">Deceased</option>
                                            </select>
                                        </div>
                                        <div>
                                            <label className="block font-semibold text-slate-600 mb-1">Documented Severity</label>
                                            <select value={severity} onChange={(e) => setSeverity(e.target.value)} className="w-full border border-slate-300 rounded-lg px-2.5 py-2 bg-white">
                                                <option value="">Not Documented</option>
                                                <option value="Mild">Mild</option>
                                                <option value="Moderate">Moderate</option>
                                                <option value="Severe">Severe</option>
                                                <option value="Critical">Critical</option>
                                            </select>
                                        </div>
                                        <div>
                                            <label className="block font-semibold text-slate-600 mb-1">Symptom Onset Date</label>
                                            <input type="date" value={onsetDate} onChange={(e) => setOnsetDate(e.target.value)} className="w-full border border-slate-300 rounded-lg px-2.5 py-2 bg-white" />
                                        </div>
                                        <div>
                                            <label className="block font-semibold text-slate-600 mb-1">Follow-up Recommendations</label>
                                            <input type="text" value={followUpNotes} onChange={(e) => setFollowUpNotes(e.target.value)} className="w-full border border-slate-300 rounded-lg px-2.5 py-2 bg-white" placeholder="e.g., Review in 48 hours" />
                                        </div>
                                        <div className="md:col-span-2 grid grid-cols-1 sm:grid-cols-3 gap-2 pt-1 border-t border-slate-200">
                                            <div>
                                                <label className="block font-semibold text-slate-600 mb-1">Verified Exposure State</label>
                                                <input type="text" value={exposureState} onChange={(e) => setExposureState(e.target.value)} className="w-full border border-slate-300 rounded-lg px-2.5 py-2 bg-white" placeholder="Only if verified" />
                                            </div>
                                            <div>
                                                <label className="block font-semibold text-slate-600 mb-1">Exposure District</label>
                                                <input type="text" value={exposureDistrict} onChange={(e) => setExposureDistrict(e.target.value)} className="w-full border border-slate-300 rounded-lg px-2.5 py-2 bg-white" placeholder="Optional" />
                                            </div>
                                            <label className="flex items-center gap-2 pt-5 font-semibold text-slate-700 cursor-pointer">
                                                <input type="checkbox" checked={exposureVerified} onChange={(e) => setExposureVerified(e.target.checked)} />
                                                Exposure Verified
                                            </label>
                                        </div>
                                        {appointment.status === "Completed" && (
                                            <div className="md:col-span-2">
                                                <label className="block font-semibold text-slate-600 mb-1">Correction / Revision Reason</label>
                                                <input type="text" value={changeReason} onChange={(e) => setChangeReason(e.target.value)} className="w-full border border-slate-300 rounded-lg px-2.5 py-2 bg-white" placeholder="Reason for post-finalization clinical update..." />
                                            </div>
                                        )}
                                    </div>
                                )}
                            </div>

                            {reportMessage && (
                                <p className="mb-3 text-xs font-semibold text-emerald-700 bg-emerald-50 border border-emerald-200 rounded-lg px-3 py-2">
                                    {reportMessage}
                                </p>
                            )}
                        </div>

                        {hasAccess && <ConsultationDiagnostics key={appointmentUid} appointmentId={appointmentUid} />}
                        <div className="pt-4 border-t border-slate-200 mt-6 flex flex-wrap justify-between gap-3 items-center">
                            <button
                                type="button"
                                onClick={handleSaveClinicalReport}
                                disabled={savingReport}
                                className="px-4 py-2 bg-slate-100 hover:bg-slate-200 text-slate-800 font-bold text-xs rounded-xl border border-slate-300 transition-all"
                            >
                                {savingReport
                                    ? "Saving..."
                                    : appointment.status === "Completed"
                                    ? "Save & Reprocess Clinical Correction"
                                    : "Save Clinical Draft"}
                            </button>
                            {appointment.status !== "Completed" && (
                                <button 
                                    onClick={handleCompleteConsultation}
                                    className="px-6 py-2.5 bg-emerald-600 hover:bg-emerald-700 text-white font-bold rounded-xl shadow-sm transition-all"
                                >
                                    Complete Consultation & Open Prescription Builder &rarr;
                                </button>
                            )}
                        </div>
                    </div>
                </div>

                {/* Right Panel: AI Summary & Records */}
                <div className="w-1/2 flex flex-col bg-white rounded-2xl shadow-sm border overflow-hidden">
                    {!hasAccess ? (
                        <div className="flex flex-col items-center justify-center h-full p-8 text-center bg-slate-50">
                            <div className="w-16 h-16 bg-slate-200 rounded-full flex items-center justify-center text-2xl mb-4">🔒</div>
                            <h3 className="text-lg font-bold text-slate-800 mb-2">Access Restricted</h3>
                            <p className="text-slate-500 text-sm mb-6">You need patient approval to view their medical records and generate AI summaries.</p>
                            
                            {accessRequest?.status === 'revoked' && <p className="mb-4 text-sm text-rose-700">Patient revoked access.</p>}
                            {accessRequest?.status === 'pending' ? (
                                <button className="px-6 py-2 bg-amber-500 text-white font-bold rounded-full opacity-70 cursor-not-allowed">
                                    Access Pending Approval...
                                </button>
                            ) : (
                                <button 
                                    onClick={handleRequestAccess}
                                    className="px-6 py-2 bg-blue-600 hover:bg-blue-700 text-white font-bold rounded-full shadow-sm"
                                >
                                    Request Document Access
                                </button>
                            )}
                        </div>
                    ) : (
                        <div className="flex flex-col h-full">
                            <div className="p-4 border-b bg-slate-50">
                                <h3 className="font-bold text-slate-800">AI Clinical Summary</h3>
                                <p className="text-xs text-slate-500">Grounded exclusively in patient records.</p>
                            </div>
                            
                            <div className="flex-1 overflow-y-auto p-4 flex flex-col gap-4">
                                {/* AI Chat output */}
                                {aiSummary && (
                                    <div className="bg-blue-50 border border-blue-100 rounded-xl p-4">
                                        <div className="flex items-center gap-2 mb-2">
                                            <span className="text-blue-600 font-bold text-xs uppercase tracking-wider">AI-Assisted Summary</span>
                                        </div>
                                        <div className="text-sm text-slate-700 whitespace-pre-wrap">{aiSummary}</div>
                                        
                                        {aiSources.length > 0 && (
                                            <div className="mt-4 pt-3 border-t border-blue-200">
                                                <p className="text-xs font-bold text-slate-600 mb-1">Sources:</p>
                                                <ul className="list-disc pl-4 text-xs text-slate-500">
                                                    {aiSources.map((src, i) => <li key={i}>{src}</li>)}
                                                </ul>
                                            </div>
                                        )}
                                    </div>
                                )}
                                
                                {/* Records list */}
                                <div className="mt-4 border-t pt-4">
                                    <h4 className="font-bold text-slate-700 text-sm mb-3">Available Medical Records</h4>
                                    {records.length === 0 ? (
                                        <p className="text-sm text-slate-500 italic">No records available.</p>
                                    ) : (
                                        <div className="space-y-2">
                                            {records.map(record => (
                                                <div key={record.id} className="flex justify-between items-center p-3 border rounded-lg bg-slate-50">
                                                    <div>
                                                        <p className="text-sm font-semibold text-slate-700">{record.document_title || record.record_type}</p>
                                                        <p className="text-xs text-slate-500">{new Date(record.uploaded_at).toLocaleDateString()}</p>
                                                    </div>
                                                    <button 
                                                        onClick={() => viewDocument(record)}
                                                        className="text-xs font-bold text-blue-600 hover:underline"
                                                    >
                                                        View Document
                                                    </button>
                                                </div>
                                            ))}
                                        </div>
                                    )}
                                </div>
                            </div>

                            <div className="p-4 border-t bg-white">
                                <div className="flex gap-2">
                                    <input 
                                        type="text" 
                                        value={aiPrompt}
                                        onChange={e => setAiPrompt(e.target.value)}
                                        placeholder="E.g., Summarise his diabetes history..."
                                        className="flex-1 border border-slate-300 rounded-lg px-3 py-2 text-sm outline-none focus:border-blue-500"
                                        onKeyDown={e => e.key === 'Enter' && handleGenerateAiSummary()}
                                    />
                                    <button 
                                        onClick={handleGenerateAiSummary}
                                        disabled={isGeneratingAi || !aiPrompt.trim()}
                                        className="bg-blue-600 text-white px-4 py-2 rounded-lg text-sm font-bold disabled:opacity-50"
                                    >
                                        {isGeneratingAi ? 'Generating...' : 'Generate Summary'}
                                    </button>
                                </div>
                            </div>
                        </div>
                    )}
                </div>
            </main>

            {/* Document Viewer Modal */}
            {hasAccess && viewingFile && (
                <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
                    <div className="bg-white rounded-xl shadow-2xl flex flex-col w-full max-w-4xl h-full max-h-[90vh]">
                        <div className="flex justify-between items-center p-4 border-b">
                            <h3 className="font-bold text-slate-800">Document Viewer</h3>
                            <button onClick={() => setViewingFile(null)} className="text-slate-500 hover:text-slate-800 font-bold text-xl">&times;</button>
                        </div>
                        <div className="flex-1 p-4 bg-slate-100 overflow-auto flex justify-center">
                            {viewingFile.type === 'application/pdf' ? (
                                <iframe src={viewingFile.url} className="w-full h-full border-0" title="PDF Document" />
                            ) : (
                                <img src={viewingFile.url} alt="Medical Document" className="max-w-full max-h-full object-contain" />
                            )}
                        </div>
                    </div>
                </div>
            )}
        </div>
    );
};

export default DoctorConsultation;
