import { API_BASE, VOICE_WS_URL } from "../../api";
import { useState, useEffect, useLayoutEffect, useRef, useCallback } from "react";
import { Mic, MicOff, Activity, AlertCircle, X, Volume2, VolumeX, Square, Send, Navigation, ExternalLink } from "lucide-react";
import { useAuth } from "../../hooks/useAuth";

function startRecognition(recognition) {
  try {
    recognition?.start();
  } catch {
    // The browser may already be starting recognition.
  }
}

const QUICK_PROMPTS = [
  "Find affordable alternatives for my latest prescription",
  "How much could I save on my medicines?",
  "Show my doctor's consultation location",
  "Navigate to my upcoming appointment",
  "Check my upcoming appointments",
];

const VoiceAssistant = ({ standalone = true, onClose, isOpen = true }) => {
  const { token } = useAuth();
  const [isVoiceActive, setIsVoiceActive] = useState(false);
  const [state, setState] = useState("IDLE"); // IDLE, CONNECTING, LISTENING, THINKING, SPEAKING, ERROR, PERMISSION_REQUIRED
  const [messages, setMessages] = useState([]); // { id, role: "user" | "assistant", text, timestamp, source }
  const [textInput, setTextInput] = useState("");
  const [isSpeechMuted, setIsSpeechMuted] = useState(false);
  const [micAvailable, setMicAvailable] = useState(true);
  const [micEnabled, setMicEnabled] = useState(false);
  const [canConfirmBooking, setCanConfirmBooking] = useState(false);
  const [pendingNavigation, setPendingNavigation] = useState(null);
  const [navigationAction, setNavigationAction] = useState(null);
  const [errorMsg, setErrorMsg] = useState("");
  const [patientName, setPatientName] = useState("");
  const [authError, setAuthError] = useState(false);

  const wsRef = useRef(null);
  const recognitionRef = useRef(null);
  const mediaStreamRef = useRef(null);
  const messagesEndRef = useRef(null);
  const activeRef = useRef(false);
  const stateRef = useRef(state);
  const mutedRef = useRef(isSpeechMuted);
  const micEnabledRef = useRef(false);
  const requestMicRef = useRef(null);
  const requestPendingRef = useRef(false);
  const responseTimerRef = useRef(null);
  const ttsTimerRef = useRef(null);

  const isCurrentlyActive = isVoiceActive && (standalone || isOpen);
  useLayoutEffect(() => {
    activeRef.current = isCurrentlyActive;
    stateRef.current = state;
    mutedRef.current = isSpeechMuted;
  }, [isCurrentlyActive, state, isSpeechMuted]);

  useEffect(() => {
    if (messagesEndRef.current) {
      messagesEndRef.current.scrollIntoView({ behavior: "smooth" });
    }
  }, [messages, state]);

  const stopAllVoiceResources = useCallback(() => {
    window.clearTimeout(responseTimerRef.current);
    window.clearTimeout(ttsTimerRef.current);
    requestPendingRef.current = false;

    if (typeof window !== "undefined" && window.speechSynthesis) {
      try {
        window.speechSynthesis.cancel();
      } catch (e) {
        console.warn("Failed to cancel speech synthesis:", e);
      }
    }

    if (recognitionRef.current) {
      try {
        recognitionRef.current.onresult = null;
        recognitionRef.current.onerror = null;
        recognitionRef.current.onend = null;
        recognitionRef.current.abort();
        recognitionRef.current.stop();
      } catch {
        // Recognition may already be stopped.
      }
      recognitionRef.current = null;
    }

    if (mediaStreamRef.current) {
      try {
        mediaStreamRef.current.getTracks().forEach((track) => track.stop());
      } catch {
        // Stream may already be released.
      }
      mediaStreamRef.current = null;
    }

    if (wsRef.current) {
      try {
        wsRef.current.onopen = null;
        wsRef.current.onmessage = null;
        wsRef.current.onerror = null;
        wsRef.current.onclose = null;
        wsRef.current.close();
      } catch {
        // Connection may already be closed.
      }
      wsRef.current = null;
    }
  }, []);

  useEffect(() => {
    setPatientName("");
    setIsVoiceActive(false);
    setState("IDLE");
    stopAllVoiceResources();
    setAuthError(!token);
    if (!token) {
      return;
    }
    const controller = new AbortController();

    const fetchProfile = async () => {
      try {
        const res = await fetch(`${API_BASE}/patient/me`, {
          headers: { Authorization: `Bearer ${token}` },
          signal: controller.signal,
        });
        if (res.ok) {
          const data = await res.json();
          if (!controller.signal.aborted) setPatientName(data.full_name || data.first_name || "Patient");
        } else if (!controller.signal.aborted) {
          setAuthError(true);
        }
      } catch (err) {
        if (!controller.signal.aborted) console.error("Failed to fetch patient profile for Voice Assistant:", err);
      }
    };

    fetchProfile();
    return () => controller.abort();
  }, [token, stopAllVoiceResources]);

  useEffect(() => {
    if (!standalone && !isOpen) {
      setIsVoiceActive(false);
      setState("IDLE");
      stopAllVoiceResources();
    }
  }, [isOpen, standalone, stopAllVoiceResources]);

  useEffect(() => {
    return () => {
      stopAllVoiceResources();
    };
  }, [stopAllVoiceResources]);

  const addMessage = useCallback((role, text, source = "voice") => {
    setMessages((prev) => [
      ...prev,
      {
        id: Date.now().toString() + Math.random().toString(),
        role,
        text,
        timestamp: new Date().toISOString(),
        source,
      },
    ]);
  }, []);

  const resumeListening = useCallback(() => {
    window.clearTimeout(ttsTimerRef.current);
    if (!activeRef.current || requestPendingRef.current) return;
    setState("LISTENING");
    if (micEnabledRef.current && recognitionRef.current) {
      startRecognition(recognitionRef.current);
    }
  }, []);

  const speak = useCallback((text) => {
    if (!activeRef.current || !text) return;

    if (mutedRef.current || typeof window === "undefined" || !window.speechSynthesis) {
      resumeListening();
      return;
    }

    const synth = window.speechSynthesis;
    if (synth.speaking || synth.pending) {
      synth.cancel();
    }

    const utterance = new SpeechSynthesisUtterance(text);
    const availableVoices = synth.getVoices ? synth.getVoices() : [];
    const englishVoices = availableVoices.filter((voice) => /^en(?:-|_)/i.test(voice.lang));
    const selectedVoice = englishVoices.find((voice) => voice.localService && voice.lang.toLowerCase() === "en-in")
      ?? englishVoices.find((voice) => voice.localService && voice.default)
      ?? englishVoices.find((voice) => voice.localService)
      ?? englishVoices.find((voice) => voice.lang.toLowerCase() === "en-in")
      ?? englishVoices.find((voice) => voice.default);
    if (selectedVoice) utterance.voice = selectedVoice;
    utterance.lang = selectedVoice?.lang ?? "en-IN";
    utterance.rate = 0.96;

    utterance.onstart = () => {
      if (!activeRef.current) {
        synth.cancel();
        return;
      }
      setState("SPEAKING");
    };

    utterance.onerror = () => resumeListening();
    utterance.onend = () => resumeListening();

    // Prevent indefinite SPEAKING state if browser speechSynthesis.onend never fires.
    window.clearTimeout(ttsTimerRef.current);
    const estimatedMs = Math.min(20000, Math.max(4500, text.length * 85));
    ttsTimerRef.current = window.setTimeout(() => {
      if (activeRef.current && stateRef.current === "SPEAKING") {
        try {
          synth.cancel();
        } catch {
          // Ignore cancel errors.
        }
        resumeListening();
      }
    }, estimatedMs);

    try {
      synth.speak(utterance);
    } catch {
      resumeListening();
    }
  }, [resumeListening]);

  const sendUserTurn = useCallback((rawText, source = "text") => {
    const trimmed = String(rawText || "").trim();
    if (!trimmed) return;
    if (trimmed.length > 1000) {
      setErrorMsg("Please keep your request under 1,000 characters.");
      return;
    }
    const ws = wsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      setErrorMsg("Voice assistant is still connecting. Give it a second and try again.");
      return;
    }
    if (requestPendingRef.current) return;

    requestPendingRef.current = true;
    window.clearTimeout(ttsTimerRef.current);
    if (typeof window !== "undefined" && window.speechSynthesis) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        // Ignore cancel errors.
      }
    }
    if (recognitionRef.current) {
      try {
        recognitionRef.current.abort();
      } catch {
        // Ignore abort errors.
      }
    }

    setErrorMsg("");
    setCanConfirmBooking(false);
    setState("THINKING");
    addMessage("user", trimmed, source);
    ws.send(JSON.stringify({ text: trimmed }));
    window.clearTimeout(responseTimerRef.current);
    responseTimerRef.current = window.setTimeout(() => {
      requestPendingRef.current = false;
      setErrorMsg("That took too long. Check your appointments before retrying a booking.");
      setState("ERROR");
      setIsVoiceActive(false);
    }, 35000);
  }, [addMessage]);

  useEffect(() => {
    if (!token || !isVoiceActive || (!standalone && !isOpen) || authError) {
      return;
    }

    let isSubscribed = true;
    let recoveryTimer;
    let recognitionTimer;
    requestPendingRef.current = true;

    const stopWithError = (message) => {
      window.clearTimeout(responseTimerRef.current);
      window.clearTimeout(ttsTimerRef.current);
      requestPendingRef.current = false;
      setErrorMsg(message);
      setState("ERROR");
      setIsVoiceActive(false);
    };

    const initRecognition = () => {
      const SpeechRecognition =
        typeof window !== "undefined" &&
        (window.SpeechRecognition || window.webkitSpeechRecognition);

      if (!SpeechRecognition) {
        if (isSubscribed) {
          setMicAvailable(false);
          setErrorMsg("This browser can’t listen to speech. You can keep chatting here by typing.");
        }
        return null;
      }

      setMicAvailable(true);
      const recognition = new SpeechRecognition();
      recognition.continuous = true;
      recognition.interimResults = false;
      recognition.lang = "en-IN";

      recognition.onresult = (event) => {
        if (!isSubscribed || !activeRef.current) return;

        let finalTranscript = "";
        for (let i = event.resultIndex; i < event.results.length; ++i) {
          if (event.results[i].isFinal) {
            finalTranscript += event.results[i][0].transcript;
          }
        }
        const transcript = finalTranscript.trim();
        if (!transcript || requestPendingRef.current) return;
        sendUserTurn(transcript, "voice");
      };

      recognition.onerror = (event) => {
        if (!isSubscribed || !activeRef.current) return;
        if (event.error === "not-allowed") {
          setMicAvailable(false);
          setState("PERMISSION_REQUIRED");
        } else if (event.error !== "no-speech" && event.error !== "aborted") {
          setMicAvailable(false);
          setErrorMsg("Microphone speech recognition is unavailable right now — you can keep chatting by typing below.");
          if (stateRef.current !== "THINKING") {
            setState("LISTENING");
          }
        }
      };

      recognition.onend = () => {
        if (!isSubscribed || !activeRef.current) return;
        clearTimeout(recognitionTimer);
        recognitionTimer = window.setTimeout(() => {
          if (isSubscribed && activeRef.current && micEnabledRef.current && !requestPendingRef.current && stateRef.current === "LISTENING") {
            startRecognition(recognitionRef.current);
          }
        }, 120);
      };

      return recognition;
    };

    requestMicRef.current = () => {
      recognitionRef.current ??= initRecognition();
      if (recognitionRef.current && !requestPendingRef.current && stateRef.current !== "SPEAKING") {
        startRecognition(recognitionRef.current);
      }
    };

    let ws;
    try {
      ws = new WebSocket(VOICE_WS_URL, ["vritan.voice", token]);
    } catch {
      stopWithError("Could not connect to VRITAN Voice. Please try again.");
      return;
    }
    wsRef.current = ws;
    window.clearTimeout(responseTimerRef.current);
    responseTimerRef.current = window.setTimeout(() => {
      stopWithError("Voice service took too long to connect. You can retry or manage appointments from the Appointments tab.");
    }, 25000);

    ws.onopen = () => {
      if (!isSubscribed || !activeRef.current) {
        ws.close();
      }
    };

    ws.onmessage = (event) => {
      if (!isSubscribed || !activeRef.current) return;

      let data;
      try {
        data = JSON.parse(event.data);
      } catch (err) {
        console.error("Failed to parse websocket message", err);
        return;
      }

      if (data.type === "ERROR") {
        window.clearTimeout(responseTimerRef.current);
        requestPendingRef.current = false;
        setState("ERROR");
        setErrorMsg(data.error || "Something went wrong with the voice connection.");
        clearTimeout(recoveryTimer);
        recoveryTimer = setTimeout(() => {
          if (isSubscribed && activeRef.current && ws.readyState === WebSocket.OPEN) {
            setState("LISTENING");
            setErrorMsg("");
            if (micEnabledRef.current && recognitionRef.current) {
              startRecognition(recognitionRef.current);
            }
          }
        }, 3000);
      } else if (data.type === "SPEAKING") {
        window.clearTimeout(responseTimerRef.current);
        requestPendingRef.current = false;
        if (data.text === "VOICE_NOT_CONFIGURED") {
          stopWithError("VRITAN Voice needs an active Gemini connection. You can still book appointments from the Appointments page.");
          return;
        }
        let responseText = data.text;
        setCanConfirmBooking(data.state?.appointment_state === "READY_FOR_CONFIRMATION");
        setPendingNavigation(data.state?.pending_navigation || null);
        if (data.state?.navigation_action) {
          setNavigationAction(data.state.navigation_action);
        }
        let isRecoverableFallback = false;
        if (data.text === "AI_QUOTA_EXCEEDED") {
          responseText = "I've hit my AI usage limit for the moment, so I can't reply right now. You can still book or manage appointments on your dashboard.";
          isRecoverableFallback = true;
        } else if (data.text === "AI_PARSE_ERROR") {
          responseText = "Sorry, I didn't quite catch that cleanly. Could you say or type that again?";
          isRecoverableFallback = true;
        } else if (data.text === "AI_PROVIDER_UNAVAILABLE") {
          responseText = "I'm having trouble reaching the AI assistant right now. Give it a moment and try again, or use the Appointments page.";
          isRecoverableFallback = true;
        } else if (data.text === "AI_TIMEOUT") {
          responseText = "That took a bit longer than expected. Mind repeating that for me?";
          isRecoverableFallback = true;
        }

        addMessage("assistant", responseText, "assistant");
        if (micEnabledRef.current && !recognitionRef.current) {
          recognitionRef.current = initRecognition();
        }
        if (isRecoverableFallback) {
          setState("LISTENING");
          if (micEnabledRef.current && recognitionRef.current) {
            startRecognition(recognitionRef.current);
          }
        } else {
          speak(responseText);
        }
      } else if (data.type === "THINKING") {
        setState("THINKING");
      }
    };

    ws.onerror = (e) => {
      console.error("Voice WebSocket error:", e);
      if (isSubscribed && activeRef.current) {
        window.clearTimeout(responseTimerRef.current);
        requestPendingRef.current = false;
        setErrorMsg("Voice service connection interrupted. Click Start Conversation to reconnect.");
        setState("ERROR");
        setIsVoiceActive(false);
      }
    };

    ws.onclose = () => {
      window.clearTimeout(responseTimerRef.current);
      requestPendingRef.current = false;
      if (isSubscribed && activeRef.current) {
        setIsVoiceActive(false);
        setState((current) => (current === "ERROR" ? current : "IDLE"));
      }
    };

    return () => {
      isSubscribed = false;
      requestMicRef.current = null;
      clearTimeout(recoveryTimer);
      clearTimeout(recognitionTimer);
      stopAllVoiceResources();
    };
  }, [isVoiceActive, isOpen, standalone, authError, addMessage, speak, sendUserTurn, stopAllVoiceResources, token]);

  const startVoiceSession = (useMic = false) => {
    if (authError) return;
    setErrorMsg("");
    stopAllVoiceResources();
    micEnabledRef.current = useMic === true;
    setMicEnabled(micEnabledRef.current);
    setCanConfirmBooking(false);
    setIsVoiceActive(true);
    setState("CONNECTING");
  };

  const stopVoiceSession = () => {
    micEnabledRef.current = false;
    setMicEnabled(false);
    setCanConfirmBooking(false);
    setIsVoiceActive(false);
    setState("IDLE");
    stopAllVoiceResources();
  };

  const handleClose = () => {
    stopVoiceSession();
    if (onClose) {
      onClose();
    }
  };

  const handleMicClick = () => {
    if (!isVoiceActive) {
      startVoiceSession(true);
      return;
    }

    if (state === "PERMISSION_REQUIRED") {
      navigator.mediaDevices
        ?.getUserMedia({ audio: true })
        .then((stream) => {
          stream.getTracks().forEach((track) => track.stop());
          if (!activeRef.current) return;
          setMicAvailable(true);
          setErrorMsg("");
          setState("LISTENING");
          if (recognitionRef.current) {
            startRecognition(recognitionRef.current);
          }
        })
        .catch(() => {
          setState("PERMISSION_REQUIRED");
        });
      return;
    }

    const next = !micEnabledRef.current;
    micEnabledRef.current = next;
    setMicEnabled(next);
    if (next) requestMicRef.current?.();
    else recognitionRef.current?.abort();
  };

  const handleTextSubmit = (e) => {
    e.preventDefault();
    if (!textInput.trim()) return;
    const msg = textInput;
    setTextInput("");
    if (!isVoiceActive) {
      startVoiceSession();
      return;
    }
    sendUserTurn(msg, "text");
  };

  const getStatusDisplay = () => {
    if (!isVoiceActive) return "Ready";
    switch (state) {
      case "CONNECTING":
        return "Connecting...";
      case "LISTENING":
        return micEnabled && micAvailable ? "Listening" : "Ready";
      case "THINKING":
        return "Thinking...";
      case "SPEAKING":
        return "Speaking...";
      case "ERROR":
        return "Disconnected";
      case "PERMISSION_REQUIRED":
        return "Type or Allow Mic";
      case "IDLE":
        return "Paused";
      default:
        return "Ready";
    }
  };

  const containerClass = standalone
    ? "flex flex-col items-center justify-center min-h-screen bg-gray-50 p-4 sm:p-6"
    : "flex flex-col h-full w-full bg-white shadow-xl";

  const cardClass = standalone
    ? "w-full max-w-md bg-white rounded-2xl shadow-xl overflow-hidden flex flex-col border border-gray-100 min-h-[540px] max-h-[85vh]"
    : "w-full h-full flex flex-col";

  return (
    <div className={containerClass}>
      <div className={cardClass}>
        {/* Header */}
        <div className="bg-indigo-600 p-4 text-white flex flex-col space-y-2 flex-shrink-0">
          <div className="flex items-center justify-between">
            <div className="flex items-center space-x-2">
              <Activity
                className={`w-6 h-6 ${
                  isVoiceActive && (state === "LISTENING" || state === "SPEAKING")
                    ? "text-green-300"
                    : "text-indigo-200"
                }`}
              />
              <h2 className="text-xl font-bold">VRITAN Voice</h2>
            </div>
            <div className="flex items-center space-x-2">
              <button
                type="button"
                onClick={() => {
                  const nextMuted = !isSpeechMuted;
                  setIsSpeechMuted(nextMuted);
                  if (nextMuted && typeof window !== "undefined" && window.speechSynthesis) {
                    window.speechSynthesis.cancel();
                    if (state === "SPEAKING") resumeListening();
                  }
                }}
                className="p-1.5 hover:bg-indigo-500 rounded-full transition-colors text-white"
                aria-label={isSpeechMuted ? "Unmute Voice Output" : "Mute Voice Output"}
                title={isSpeechMuted ? "Unmute Voice Output" : "Mute Voice Output"}
              >
                {isSpeechMuted ? <VolumeX className="w-4 h-4" /> : <Volume2 className="w-4 h-4" />}
              </button>
              <span
                className={`text-xs font-semibold px-2.5 py-1 rounded-full uppercase tracking-wider transition-colors ${
                  !isVoiceActive
                    ? "bg-indigo-500/80 text-white"
                    : state === "ERROR" || state === "PERMISSION_REQUIRED"
                    ? "bg-red-500 text-white"
                    : state === "LISTENING"
                    ? "bg-green-500 text-white"
                    : state === "SPEAKING"
                    ? "bg-amber-500 text-white"
                    : state === "THINKING"
                    ? "bg-purple-500 text-white"
                    : "bg-indigo-500 text-white"
                }`}
              >
                {getStatusDisplay()}
              </span>
              {!standalone && (
                <button
                  onClick={handleClose}
                  className="p-1 hover:bg-indigo-500 rounded-full transition-colors text-white"
                  aria-label="Close Assistant"
                  title="Close Assistant"
                >
                  <X className="w-5 h-5" />
                </button>
              )}
            </div>
          </div>
          {patientName && (
            <div>
              <p className="text-sm font-medium text-indigo-100">
                Hey <span className="text-white font-semibold">{patientName}</span> 👋
              </p>
            </div>
          )}
        </div>

        {/* Conversation Area */}
        <div className="flex-1 p-4 flex flex-col space-y-3 overflow-y-auto min-h-[280px] bg-slate-50/50">
          {state === "PERMISSION_REQUIRED" && (
            <div className="bg-orange-50 p-3.5 rounded-xl flex flex-col space-y-2 border border-orange-200">
              <div className="flex items-start space-x-2 text-orange-800">
                <AlertCircle className="w-5 h-5 flex-shrink-0 mt-0.5" />
                <p className="text-xs sm:text-sm font-medium">
                  Microphone access is blocked. You can still type your message below, or enable the mic.
                </p>
              </div>
              <button
                onClick={handleMicClick}
                className="self-start text-xs font-semibold bg-orange-100 hover:bg-orange-200 text-orange-900 px-3 py-1.5 rounded-lg transition-colors"
              >
                Enable Microphone
              </button>
            </div>
          )}

          {errorMsg && (
            <div className="bg-red-50 p-3 rounded-xl flex items-start space-x-2 text-red-700 border border-red-200">
              <AlertCircle className="w-5 h-5 flex-shrink-0 mt-0.5" />
              <div className="flex-1 text-sm">
                <p>{errorMsg}</p>
                {!isVoiceActive && !authError && (
                  <button
                    type="button"
                    onClick={startVoiceSession}
                    className="mt-2 text-xs font-semibold px-3 py-1 bg-red-100 hover:bg-red-200 text-red-800 rounded-lg"
                  >
                    Reconnect Voice
                  </button>
                )}
              </div>
            </div>
          )}

          {!isVoiceActive && messages.length === 0 && (
            <div className="flex-1 flex flex-col items-center justify-center p-5 text-center space-y-4 my-auto">
              <div className="w-16 h-16 rounded-2xl bg-indigo-50 border border-indigo-100 flex items-center justify-center text-indigo-600 shadow-sm">
                <Volume2 className="w-8 h-8" />
              </div>
              <div>
                <h3 className="text-base font-semibold text-slate-800">
                  Chat or Talk with VRITAN
                </h3>
                <p className="text-slate-500 text-xs sm:text-sm mt-1 max-w-[270px] mx-auto leading-relaxed">
                  Ask naturally for a doctor, check your appointments, or book a slot hands-free or by typing.
                </p>
              </div>
              <button
                onClick={startVoiceSession}
                className="inline-flex items-center space-x-2 px-5 py-2.5 bg-indigo-600 hover:bg-indigo-700 active:scale-95 text-white text-sm font-semibold rounded-xl shadow-md transition-all focus:outline-none focus:ring-4 focus:ring-indigo-200"
              >
                <Mic className="w-4 h-4" />
                <span>Start Conversation</span>
              </button>
            </div>
          )}

          {messages.map((msg) => (
            <div
              key={msg.id}
              className={`flex flex-col space-y-1 ${
                msg.role === "user" ? "items-end" : "items-start"
              }`}
            >
              <span className="text-[10px] font-semibold text-slate-400 uppercase tracking-wider mx-1">
                {msg.role === "user" ? "You" : "VRITAN"}
              </span>
              <div
                className={`p-3 rounded-2xl max-w-[85%] text-sm leading-relaxed shadow-sm ${
                  msg.role === "user"
                    ? "bg-indigo-600 text-white rounded-tr-sm"
                    : "bg-white text-slate-800 border border-slate-100 rounded-tl-sm"
                }`}
              >
                <p>{msg.text}</p>
              </div>
            </div>
          ))}

          {/* Quick prompts right after greeting */}
          {isVoiceActive && state === "LISTENING" && messages.length <= 1 && (
            <div className="flex flex-wrap gap-1.5 pt-1">
              {QUICK_PROMPTS.map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  onClick={() => sendUserTurn(prompt, "text")}
                  className="text-xs px-2.5 py-1.5 rounded-full bg-indigo-50 text-indigo-700 hover:bg-indigo-100 border border-indigo-100 transition-colors"
                >
                  {prompt}
                </button>
              ))}
            </div>
          )}

          {canConfirmBooking && isVoiceActive && state !== "THINKING" && (
            <div className="flex flex-wrap gap-2">
              <button type="button" onClick={() => sendUserTurn("Yes, book it")}
                className="rounded-full bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white">Book this time</button>
              <button type="button" onClick={() => sendUserTurn("How much is the visit?")}
                className="rounded-full border border-indigo-200 px-3 py-1.5 text-xs font-semibold text-indigo-700">Check the fee</button>
            </div>
          )}

          {pendingNavigation && isVoiceActive && state !== "THINKING" && (
            <div className="rounded-xl border border-indigo-200 bg-indigo-50 p-3 text-xs space-y-2">
              <p className="font-semibold text-indigo-900">
                Ready to open Google Maps to {pendingNavigation.destination_name}
              </p>
              {pendingNavigation.full_address && (
                <p className="text-indigo-700">{pendingNavigation.full_address}</p>
              )}
              {pendingNavigation.coordinate_warning && (
                <p className="text-amber-800 bg-amber-50 border border-amber-200 rounded px-2 py-1">
                  {pendingNavigation.coordinate_warning}
                </p>
              )}
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() => sendUserTurn("Yes, open Google Maps")}
                  className="inline-flex items-center gap-1 rounded-full bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700"
                >
                  <Navigation className="w-3.5 h-3.5" />
                  Confirm &amp; Open Google Maps
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setPendingNavigation(null);
                    sendUserTurn("No, cancel navigation");
                  }}
                  className="rounded-full border border-indigo-200 bg-white px-3 py-1.5 text-xs font-semibold text-indigo-700"
                >
                  Cancel
                </button>
              </div>
            </div>
          )}

          {navigationAction?.directions_url && (
            <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="font-bold text-emerald-900">
                  Google Maps Ready — {navigationAction.destination_name}
                </span>
                <button
                  type="button"
                  onClick={() => setNavigationAction(null)}
                  className="text-emerald-700 hover:underline"
                >
                  Dismiss
                </button>
              </div>
              {navigationAction.full_address && (
                <p className="text-emerald-800">{navigationAction.full_address}</p>
              )}
              <a
                href={navigationAction.directions_url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600 text-white font-semibold hover:bg-emerald-700"
              >
                <ExternalLink className="w-3.5 h-3.5" />
                Open Google Maps Directions
              </a>
            </div>
          )}

          {/* Show loading dots ONLY while connecting or waiting for AI reply */}
          {isVoiceActive && (state === "CONNECTING" || state === "THINKING") && (
            <div className="flex items-center space-x-2 py-1.5 px-2 text-xs text-slate-500">
              <div className="flex space-x-1">
                <div className="w-2 h-2 bg-indigo-500 rounded-full animate-bounce" style={{ animationDelay: "0ms" }} />
                <div className="w-2 h-2 bg-indigo-500 rounded-full animate-bounce" style={{ animationDelay: "150ms" }} />
                <div className="w-2 h-2 bg-indigo-500 rounded-full animate-bounce" style={{ animationDelay: "300ms" }} />
              </div>
              <span>{state === "CONNECTING" ? "Connecting..." : "Checking..."}</span>
            </div>
          )}

          <div ref={messagesEndRef} />
        </div>

        {/* Interactive Message Bar + Voice Controls */}
        <div className="bg-white p-3.5 border-t border-slate-100 space-y-2.5 flex-shrink-0">
          {isVoiceActive && !authError && (
            <form onSubmit={handleTextSubmit} className="flex items-center gap-2">
              <input
                type="text"
                aria-label="Message VRITAN Voice"
                value={textInput}
                onChange={(e) => setTextInput(e.target.value)}
                placeholder={micEnabled && micAvailable ? "Speak or type a message…" : "Type a message…"}
                disabled={state === "CONNECTING" || state === "THINKING"}
                className="flex-1 px-3 py-2 text-sm border border-slate-200 rounded-xl focus:outline-none focus:ring-2 focus:ring-indigo-400 disabled:bg-slate-50"
              />
              <button
                type="submit"
                disabled={!textInput.trim() || state === "CONNECTING" || state === "THINKING"}
                aria-label="Send message"
                className="p-2.5 bg-indigo-600 hover:bg-indigo-700 disabled:opacity-40 text-white rounded-xl transition-colors"
              >
                <Send className="w-4 h-4" />
              </button>
            </form>
          )}

          <div className="flex items-center justify-between">
            <div className="text-xs text-slate-400 font-medium">
              {isVoiceActive
                ? micEnabled && micAvailable ? "Microphone on" : "Microphone off"
                : "Type or talk"}
            </div>

            <div className="flex items-center space-x-2">
              {isVoiceActive && (
                <button
                  onClick={stopVoiceSession}
                  className="px-3 py-1.5 bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-semibold rounded-lg transition-colors flex items-center space-x-1"
                  title="End conversation"
                >
                  <Square className="w-3.5 h-3.5" />
                  <span>Stop</span>
                </button>
              )}

              {!authError && (
                <button
                  onClick={handleMicClick}
                  className={`w-10 h-10 rounded-full flex items-center justify-center shadow-md transition-all ${
                    isVoiceActive
                      ? state === "SPEAKING"
                        ? "bg-amber-500 text-white hover:bg-amber-600"
                        : "bg-red-500 text-white hover:bg-red-600"
                      : "bg-indigo-600 text-white hover:bg-indigo-700 hover:scale-105"
                  }`}
                  aria-label={micEnabled && isVoiceActive ? "Turn microphone off" : "Turn microphone on"}
                  aria-pressed={micEnabled && isVoiceActive}
                  title={micEnabled && isVoiceActive ? "Turn microphone off" : "Turn microphone on"}
                >
                  {micEnabled && isVoiceActive ? <MicOff className="w-4 h-4" /> : <Mic className="w-4 h-4" />}
                </button>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

export default VoiceAssistant;
