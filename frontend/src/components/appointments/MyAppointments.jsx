import { useState, useEffect } from 'react';
import { appointmentsApi } from '../../api/appointments';
import LocationActions from '../LocationActions';
import { formatIndianDate } from '../../utils/dateTime';
import Modal from '../ui/Modal';

const MyAppointments = () => {
    const [activeTab, setActiveTab] = useState('upcoming');
    const [appointments, setAppointments] = useState([]);
    const [isLoading, setIsLoading] = useState(true);
    const [error, setError] = useState(null);
    const [selectedApt, setSelectedApt] = useState(null);
    const [isCancelling, setIsCancelling] = useState(false);
    const [rescheduleApt, setRescheduleApt] = useState(null);
    const [rescheduleDate, setRescheduleDate] = useState('');
    const [rescheduleSlots, setRescheduleSlots] = useState([]);
    const [loadingRescheduleSlots, setLoadingRescheduleSlots] = useState(false);
    const [selectedRescheduleSlot, setSelectedRescheduleSlot] = useState(null);
    const [isRescheduling, setIsRescheduling] = useState(false);
    const [rescheduleError, setRescheduleError] = useState('');
    const [confirmingLocationUid, setConfirmingLocationUid] = useState(null);

    const handleConfirmLocationChange = async (aptUid, action) => {
        setConfirmingLocationUid(aptUid);
        try {
            await appointmentsApi.confirmLocationChange(aptUid, action);
            await fetchAppointments(true);
            if (selectedApt && (selectedApt.appointment_uid || selectedApt.id) === aptUid) {
                setSelectedApt(null);
            }
        } catch (err) {
            alert(err?.message || "Failed to update location confirmation.");
        } finally {
            setConfirmingLocationUid(null);
        }
    };

    const fetchAppointments = async (silent = false) => {
        if (!silent) setIsLoading(true);
        try {
            const data = await appointmentsApi.getAppointments();
            setAppointments(data || []);
        } catch (err) {
            console.error("Failed to fetch appointments", err);
            setError("Failed to load appointments");
        } finally {
            setIsLoading(false);
        }
    };

    useEffect(() => {
        fetchAppointments();
        const interval = setInterval(() => fetchAppointments(true), 5000);
        return () => clearInterval(interval);
    }, []);

    const handleCancel = async (id) => {
        if (!window.confirm("Are you sure you want to cancel this appointment?")) return;
        
        setIsCancelling(true);
        try {
            await appointmentsApi.cancelAppointment(id);
            await fetchAppointments(); // refresh
        } catch (err) {
            console.error("Cancellation failed", err);
            alert("Failed to cancel appointment.");
        } finally {
            setIsCancelling(false);
        }
    };

    const loadRescheduleSlots = async (doctorId, targetDate) => {
        if (!doctorId || !targetDate) return;
        setLoadingRescheduleSlots(true);
        setRescheduleError('');
        setSelectedRescheduleSlot(null);
        try {
            const slots = await appointmentsApi.getAvailableSlots(doctorId, targetDate);
            setRescheduleSlots((slots || []).filter((s) => s.available));
        } catch (err) {
            setRescheduleSlots([]);
            setRescheduleError(err?.message || 'Unable to load slots for this date.');
        } finally {
            setLoadingRescheduleSlots(false);
        }
    };

    const openRescheduleModal = (apt) => {
        const nextDay = new Date();
        nextDay.setDate(nextDay.getDate() + 1);
        const initialDate = apt.date || nextDay.toISOString().slice(0, 10);
        setRescheduleApt(apt);
        setRescheduleDate(initialDate);
        loadRescheduleSlots(apt.doctor_id, initialDate);
    };

    const handleConfirmReschedule = async () => {
        if (!rescheduleApt || !selectedRescheduleSlot) return;
        setIsRescheduling(true);
        setRescheduleError('');
        try {
            await appointmentsApi.rescheduleAppointment(rescheduleApt.appointment_uid || rescheduleApt.id, {
                new_date: rescheduleDate,
                new_time: selectedRescheduleSlot.time,
                new_slot_id: typeof selectedRescheduleSlot.id === 'number' ? selectedRescheduleSlot.id : undefined,
            });
            setRescheduleApt(null);
            await fetchAppointments();
        } catch (err) {
            setRescheduleError(err?.message || 'Failed to reschedule appointment.');
        } finally {
            setIsRescheduling(false);
        }
    };

    const upcomingStatuses = ['Requested', 'Confirmed', 'Booked', 'Upcoming', 'Rescheduled', 'Checked-In', 'Waiting', 'In Progress', 'Consultation Started'];
    const filtered = appointments.filter(a => 
        (activeTab === 'upcoming' && upcomingStatuses.includes(a.status)) || 
        (activeTab === 'completed' && ['Completed', 'Prescription Generated', 'Lab Tests Ordered'].includes(a.status)) ||
        (activeTab === 'cancelled' && a.status === 'Cancelled') ||
        (activeTab === 'missed' && a.status === 'Missed')
    );

    return (
        <div className="py-4">
            <div className="flex gap-4 mb-6 border-b pb-2">
                {['upcoming', 'completed', 'cancelled', 'missed'].map(tab => (
                    <button
                        key={tab}
                        onClick={() => setActiveTab(tab)}
                        className={`pb-2 px-2 capitalize font-medium text-sm transition-colors relative ${
                            activeTab === tab ? 'text-blue-600' : 'text-gray-500 hover:text-gray-700'
                        }`}
                    >
                        {tab}
                        {activeTab === tab && (
                            <span className="absolute bottom-[-9px] left-0 w-full h-0.5 bg-blue-600 rounded-t-lg"></span>
                        )}
                    </button>
                ))}
            </div>

            <div className="space-y-4">
                {isLoading && appointments.length === 0 ? (
                    <div className="text-center py-20 text-gray-500 bg-gray-50 rounded-xl border border-dashed">
                        Loading appointments...
                    </div>
                ) : error ? (
                    <div className="text-center py-20 text-red-500 bg-red-50 rounded-xl border border-red-200">
                        {error}
                    </div>
                ) : filtered.length > 0 ? filtered.map(apt => (
                    <div key={apt.id} className="bg-white border rounded-xl p-4 sm:p-5 flex flex-col lg:flex-row justify-between items-stretch lg:items-start gap-4 hover:shadow-md transition-shadow">
                        <div className="flex-1 min-w-0">
                            <div className="flex items-center gap-3 mb-2">
                                <span className={`text-xs font-bold px-2 py-1 rounded-md uppercase ${
                                    upcomingStatuses.includes(apt.status) ? 'bg-blue-50 text-blue-700' : 'bg-slate-50 text-slate-700'
                                }`}>
                                    {apt.status}
                                </span>
                                <span className="font-mono text-sm text-gray-500">Token: {apt.token}</span>
                            </div>
                            <h3 className="font-bold text-gray-900 text-lg">{apt.doctor_name || apt.doctor}</h3>
                            <p className="text-gray-500 text-sm">
                                {apt.hospital_name || apt.hospital}
                                {apt.branch_name ? ` · ${apt.branch_name}` : ''}
                            </p>
                            {apt.location_change_status === 'PENDING_CONFIRMATION' && (
                                <div className="mt-2 p-2.5 rounded-lg border border-amber-300 bg-amber-50 text-xs text-amber-900 space-y-2">
                                    <p className="font-bold">Consultation Location Updated — Confirmation Required</p>
                                    <p>{apt.location_change_notice || 'The clinic/branch address changed after booking. Please confirm before navigating.'}</p>
                                    <div className="flex flex-wrap gap-2">
                                        <button
                                            type="button"
                                            disabled={confirmingLocationUid === (apt.appointment_uid || apt.id)}
                                            onClick={() => handleConfirmLocationChange(apt.appointment_uid || apt.id, 'confirm')}
                                            className="px-2.5 py-1 bg-emerald-600 text-white rounded font-semibold hover:bg-emerald-700 disabled:opacity-50"
                                        >
                                            Confirm New Location
                                        </button>
                                        <button
                                            type="button"
                                            disabled={confirmingLocationUid === (apt.appointment_uid || apt.id)}
                                            onClick={() => handleConfirmLocationChange(apt.appointment_uid || apt.id, 'cancel')}
                                            className="px-2.5 py-1 bg-white border border-red-300 text-red-700 rounded font-semibold hover:bg-red-50 disabled:opacity-50"
                                        >
                                            Cancel Appointment
                                        </button>
                                    </div>
                                </div>
                            )}
                            {apt.location && (
                                <div className="mt-2">
                                    <LocationActions
                                        location={apt.location}
                                        title={apt.hospital_name || apt.hospital}
                                        compact
                                        disabledNavigation={apt.location_change_status === 'PENDING_CONFIRMATION'}
                                        disabledReason="Confirm the updated consultation location before starting navigation."
                                    />
                                </div>
                            )}
                        </div>

                        <div className="text-left lg:text-right shrink-0">
                            <p className="font-semibold text-gray-800">{formatIndianDate(apt.date)}</p>
                            <p className="text-blue-600 font-medium">{apt.start_time || apt.time}</p>
                        </div>

                        <div className="flex flex-wrap gap-2 w-full lg:w-auto shrink-0">
                            <button 
                                onClick={() => setSelectedApt(apt)}
                                className="flex-1 sm:flex-none px-4 py-2 border rounded-lg hover:bg-gray-50 text-sm font-medium transition-colors"
                            >
                                View
                            </button>
                            {apt.can_cancel && (
                                <>
                                    <button
                                        onClick={() => openRescheduleModal(apt)}
                                        className="flex-1 sm:flex-none px-4 py-2 border border-blue-200 text-blue-600 bg-blue-50 hover:bg-blue-100 rounded-lg text-sm font-medium transition-colors"
                                    >
                                        Reschedule
                                    </button>
                                    <button 
                                        onClick={() => handleCancel(apt.appointment_uid || apt.id)}
                                        disabled={isCancelling}
                                        className="flex-1 sm:flex-none px-4 py-2 border border-red-200 text-red-600 bg-red-50 hover:bg-red-100 rounded-lg text-sm font-medium transition-colors disabled:opacity-50"
                                    >
                                        Cancel
                                    </button>
                                </>
                            )}
                        </div>
                    </div>
                )) : (
                    <div className="text-center py-20 text-gray-500 bg-gray-50 rounded-xl border border-dashed">
                        No {activeTab} appointments found.
                    </div>
                )}
            </div>

            {/* View Details Modal */}
            <Modal
                isOpen={Boolean(selectedApt)}
                onClose={() => setSelectedApt(null)}
                title="Appointment Details"
                size="md"
                bodyClassName="space-y-4"
                footer={(
                    <div className="text-right">
                        <button
                            type="button"
                            onClick={() => setSelectedApt(null)}
                            className="px-4 py-2 bg-slate-200 hover:bg-slate-300 text-slate-700 font-medium rounded-lg text-sm transition-colors"
                        >
                            Close
                        </button>
                    </div>
                )}
            >
                {selectedApt && (
                    <>
                        <div>
                            <p className="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Doctor</p>
                            <p className="font-semibold text-slate-800">{selectedApt.doctor_name || selectedApt.doctor}</p>
                        </div>
                        <div>
                            <p className="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Hospital / Clinic</p>
                            <p className="font-medium text-slate-700">
                                {selectedApt.hospital_name || selectedApt.hospital}
                                {selectedApt.branch_name ? ` — ${selectedApt.branch_name}` : ''}
                            </p>
                        </div>
                        {selectedApt.location_change_status === 'PENDING_CONFIRMATION' && (
                            <div className="p-3 rounded-xl border border-amber-300 bg-amber-50 text-xs text-amber-900 space-y-2">
                                <p className="font-bold">Consultation Location Changed After Booking</p>
                                <p>{selectedApt.location_change_notice}</p>
                                <div className="flex gap-2">
                                    <button
                                        type="button"
                                        disabled={confirmingLocationUid === (selectedApt.appointment_uid || selectedApt.id)}
                                        onClick={() => handleConfirmLocationChange(selectedApt.appointment_uid || selectedApt.id, 'confirm')}
                                        className="px-3 py-1.5 bg-emerald-600 text-white rounded-lg font-semibold hover:bg-emerald-700"
                                    >
                                        Confirm Updated Location
                                    </button>
                                    <button
                                        type="button"
                                        disabled={confirmingLocationUid === (selectedApt.appointment_uid || selectedApt.id)}
                                        onClick={() => handleConfirmLocationChange(selectedApt.appointment_uid || selectedApt.id, 'cancel')}
                                        className="px-3 py-1.5 bg-white border border-red-300 text-red-700 rounded-lg font-semibold hover:bg-red-50"
                                    >
                                        Cancel Appointment
                                    </button>
                                </div>
                            </div>
                        )}
                        {selectedApt.location && (
                            <LocationActions
                                location={selectedApt.location}
                                title={selectedApt.hospital_name || selectedApt.hospital}
                                showOriginControls
                                disabledNavigation={selectedApt.location_change_status === 'PENDING_CONFIRMATION'}
                                disabledReason="Navigation is paused until you confirm the updated branch/clinic location."
                            />
                        )}
                        <div className="flex gap-6">
                            <div>
                                <p className="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Date</p>
                                <p className="font-medium text-slate-700">{selectedApt.date}</p>
                            </div>
                            <div>
                                <p className="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Time</p>
                                <p className="font-medium text-slate-700">{selectedApt.start_time || selectedApt.time}</p>
                            </div>
                        </div>
                        <div className="flex gap-6">
                            <div>
                                <p className="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Status</p>
                                <span className="px-2.5 py-1 bg-blue-50 text-blue-700 text-xs font-bold rounded-md uppercase border border-blue-100">
                                    {selectedApt.status}
                                </span>
                            </div>
                            <div>
                                <p className="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Token</p>
                                <p className="font-mono text-sm font-bold text-slate-600 bg-slate-100 px-2 py-1 rounded inline-block">{selectedApt.token}</p>
                            </div>
                        </div>
                    </>
                )}
            </Modal>

            {/* Reschedule Modal */}
            <Modal
                isOpen={Boolean(rescheduleApt)}
                onClose={() => setRescheduleApt(null)}
                title="Reschedule Appointment"
                subtitle={rescheduleApt ? `${rescheduleApt.doctor_name} · ${rescheduleApt.hospital_name}` : null}
                size="md"
                bodyClassName="space-y-4"
                footer={(
                    <div className="flex justify-end gap-2">
                        <button
                            type="button"
                            onClick={() => setRescheduleApt(null)}
                            className="px-4 py-2 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-lg text-sm font-medium"
                        >
                            Close
                        </button>
                        <button
                            type="button"
                            disabled={!selectedRescheduleSlot || isRescheduling}
                            onClick={handleConfirmReschedule}
                            className="px-4 py-2 bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white rounded-lg text-sm font-medium"
                        >
                            {isRescheduling ? 'Rescheduling...' : 'Confirm Reschedule'}
                        </button>
                    </div>
                )}
            >
                {rescheduleApt && (
                    <>
                        <div>
                            <label className="block text-xs font-bold text-slate-500 uppercase mb-1">New Date</label>
                            <input
                                type="date"
                                value={rescheduleDate}
                                min={new Date().toISOString().slice(0, 10)}
                                onChange={(e) => {
                                    setRescheduleDate(e.target.value);
                                    loadRescheduleSlots(rescheduleApt.doctor_id, e.target.value);
                                }}
                                className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm"
                            />
                        </div>
                        <div>
                            <label className="block text-xs font-bold text-slate-500 uppercase mb-2">Available Slots</label>
                            {loadingRescheduleSlots ? (
                                <p className="text-sm text-slate-500">Loading slots...</p>
                            ) : rescheduleSlots.length === 0 ? (
                                <p className="text-sm text-slate-500">No open slots on this date. Pick another date.</p>
                            ) : (
                                <div className="grid grid-cols-3 gap-2 max-h-40 overflow-y-auto">
                                    {rescheduleSlots.map((slot) => (
                                        <button
                                            key={slot.id}
                                            type="button"
                                            onClick={() => setSelectedRescheduleSlot(slot)}
                                            className={`py-2 px-2 rounded-lg text-xs font-semibold border ${
                                                selectedRescheduleSlot?.time === slot.time
                                                    ? 'bg-blue-600 text-white border-blue-600'
                                                    : 'bg-white text-blue-700 border-blue-200 hover:bg-blue-50'
                                            }`}
                                        >
                                            {slot.time}
                                        </button>
                                    ))}
                                </div>
                            )}
                        </div>
                        {rescheduleError && (
                            <p className="text-xs text-red-600 bg-red-50 p-2 rounded-lg">{rescheduleError}</p>
                        )}
                    </>
                )}
            </Modal>
        </div>
    );
};

export default MyAppointments;

