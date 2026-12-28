"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { createOrbScene, voiceLevel, type OrbSceneApi } from "@/lib/orbScene";
import { HandTracker, type TrackerStatus } from "@/lib/handTracker";
import ReactMarkdown from "react-markdown";
import { Copy, Check, Image as ImageIcon, Cpu, Zap, Activity, Sparkles } from "lucide-react";
import * as THREE from "three";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE || "http://127.0.0.1:5000";
const API_KEY_REQUIRED = process.env.NEXT_PUBLIC_API_KEY_REQUIRED === "true";
const API_KEY_STORAGE_KEY = "jessica-api-key";

async function apiFetch(input: string, init: RequestInit = {}) {
  const headers = new Headers(init.headers);
  if (API_KEY_REQUIRED) {
    let apiKey = sessionStorage.getItem(API_KEY_STORAGE_KEY);
    if (!apiKey) {
      apiKey = window.prompt("Enter your Jessica API access key")?.trim() || null;
      if (!apiKey) throw new Error("A Jessica API access key is required.");
      sessionStorage.setItem(API_KEY_STORAGE_KEY, apiKey);
    }
    headers.set("X-Jessica-API-Key", apiKey);
  }

  const response = await fetch(input, { ...init, headers });
  if (API_KEY_REQUIRED && response.status === 401) {
    sessionStorage.removeItem(API_KEY_STORAGE_KEY);
  }
  return response;
}

type CameraState = "off" | "starting" | "on" | "error";

type AgentMode =
  | "orchestrator"
  | "native_react"
  | "code_assistant"
  | "deep_research"
  | "live_web"
  | "morning_digest"
  | "simple";

interface TelemetryMetrics {
  latency_ms: number;
  tokens_per_sec: number;
  estimated_watts: number;
  energy_joules: number;
  gflops: number;
  agent_used: string;
  model?: string;
}

const MODE_LABEL: Record<TrackerStatus["mode"], string> = {
  idle: "STANDBY",
  spin: "SPIN",
  zoom: "ZOOM",
};

// --- Single-Source Browser Narration: Strictly Female (Kalpana / Zira) ---
// Adds a metallic ring to the voice and feeds its loudness to the orb.
let fxContext: AudioContext | null = null;
async function applyRobotFx(audio: HTMLAudioElement) {
  const ctx = (fxContext ??= new AudioContext());
  await ctx.resume();
  if (ctx.state !== "running") return; // autoplay blocked: play the plain voice
  const source = ctx.createMediaElementSource(audio);
  const bass = new BiquadFilterNode(ctx, { type: "lowshelf", frequency: 220, gain: 7 });
  const delay = new DelayNode(ctx, { delayTime: 0.012 });
  const feedback = new GainNode(ctx, { gain: 0.45 });
  const wet = new GainNode(ctx, { gain: 0.5 });
  const analyser = new AnalyserNode(ctx, { fftSize: 512 });
  source.connect(bass);
  bass.connect(analyser);
  bass.connect(delay);
  delay.connect(feedback).connect(delay);
  delay.connect(wet).connect(analyser);
  analyser.connect(ctx.destination);

  const data = new Uint8Array(analyser.fftSize);
  const tick = () => {
    if (audio.paused || audio.ended) {
      voiceLevel.value = 0;
      source.disconnect();
      analyser.disconnect();
      return;
    }
    analyser.getByteTimeDomainData(data);
    const rms = Math.sqrt(data.reduce((sum, x) => sum + ((x - 128) / 128) ** 2, 0) / data.length);
    voiceLevel.value = Math.min(1, rms * 4);
    requestAnimationFrame(tick);
  };
  audio.addEventListener("playing", tick, { once: true });
}

function speakInBrowser(text: string, onEnd?: () => void) {
  if (typeof window === "undefined" || !("speechSynthesis" in window)) {
    onEnd?.();
    return;
  }
  window.speechSynthesis.cancel();

  // Strip codeblocks and markdown symbols before reading aloud
  const withoutCode = text.replace(/```[\s\S]*?```/g, "Code block generated on screen.");
  const withoutSources = withoutCode
    .replace(/\n\s*Sources:[\s\S]*$/i, "")
    .replace(/https?:\/\/\S+/g, "");
  const cleanText = withoutSources.replace(/[*#`_\[\]]/g, "").trim();
  if (!cleanText) {
    onEnd?.();
    return;
  }

  const utterance = new SpeechSynthesisUtterance(cleanText);
  utterance.onend = onEnd || null;
  utterance.onerror = onEnd || null;
  utterance.rate = 1.0;
  utterance.pitch = 1.0;

  const isHindiOrHinglish =
    /[\u0900-\u097F]/.test(cleanText) ||
    /\b(kya|hai|kaise|ho|mera|naam|aap|tum|kar|rahe|chalo|theek|batao|kardo|kr|skte|skti|alvida|shukriya)\b/i.test(cleanText);

  const voices = window.speechSynthesis.getVoices();

  const isMale = (v: SpeechSynthesisVoice) => {
    const n = v.name.toLowerCase();
    return n.includes("david") || n.includes("ravi") || n.includes("mark") || n.includes("george") || n.includes("male");
  };

  if (isHindiOrHinglish) {
    const kalpanaVoice = voices.find((v) =>
      !isMale(v) && (v.name.toLowerCase().includes("kalpana") || v.lang === "hi-IN")
    );
    if (kalpanaVoice) {
      utterance.voice = kalpanaVoice;
    } else {
      const inFemale = voices.find((v) => !isMale(v) && (v.lang === "en-IN" || v.name.toLowerCase().includes("india")));
      if (inFemale) utterance.voice = inFemale;
    }
  } else {
    const ziraVoice = voices.find((v) => !isMale(v) && v.name.toLowerCase().includes("zira"));
    if (ziraVoice) {
      utterance.voice = ziraVoice;
    } else {
      const enFemale = voices.find((v) => !isMale(v) && (v.lang.startsWith("en-US") || v.lang.startsWith("en")));
      if (enFemale) utterance.voice = enFemale;
    }
  }

  window.speechSynthesis.speak(utterance);
}

// --- Custom Markdown Code Block with Copy Button ---
function CodeBlock({ language, value }: { language: string; value: string }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = () => {
    navigator.clipboard.writeText(value);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <div style={{ margin: "10px 0", borderRadius: "6px", overflow: "hidden", background: "#0a0d14", border: "1px solid #1a2942" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "6px 12px", background: "#06090e", borderBottom: "1px solid #1a2942" }}>
        <span style={{ fontSize: "11px", color: "#00e5ff", fontFamily: "monospace", textTransform: "uppercase" }}>{language || "code"}</span>
        <button
          onClick={handleCopy}
          style={{ background: "transparent", border: "none", color: copied ? "#00ff66" : "#88a0c0", cursor: "pointer", display: "flex", alignItems: "center", gap: "4px", fontSize: "11px" }}
        >
          {copied ? <Check size={13} /> : <Copy size={13} />}
          {copied ? "COPIED" : "COPY CODE"}
        </button>
      </div>
      <pre style={{ margin: 0, padding: "12px", overflowX: "auto", fontSize: "12px", color: "#e2e8f0", fontFamily: "Consolas, monospace", lineHeight: "1.4" }}>
        <code>{value}</code>
      </pre>
    </div>
  );
}

// --- Viewport-Centered Black Hole Singularity (STANK Mode) ---
function BlackHoleView() {
  const mountRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const container = mountRef.current;
    if (!container) return;

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(45, window.innerWidth / window.innerHeight, 0.1, 1000);
    camera.position.set(0, 0, 30);
    camera.lookAt(0, 0, 0);

    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setSize(window.innerWidth, window.innerHeight);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    container.appendChild(renderer.domElement);

    const coreGeo = new THREE.SphereGeometry(3.6, 64, 64);
    const coreMat = new THREE.MeshBasicMaterial({ color: 0xff0044, wireframe: true, transparent: true, opacity: 0.85 });
    const singularityCore = new THREE.Mesh(coreGeo, coreMat);
    scene.add(singularityCore);

    const eventHorizon = new THREE.Mesh(new THREE.SphereGeometry(4.8, 64, 64), new THREE.MeshBasicMaterial({ color: 0x000000 }));
    scene.add(eventHorizon);

    const photonRing = new THREE.Mesh(
      new THREE.RingGeometry(5.2, 6.4, 64),
      new THREE.MeshBasicMaterial({ color: 0xff3b00, side: THREE.DoubleSide, transparent: true, opacity: 0.85 })
    );
    photonRing.rotation.x = Math.PI / 2.3;
    scene.add(photonRing);

    const particleCount = 14000;
    const posArray = new Float32Array(particleCount * 3);
    const colorArray = new Float32Array(particleCount * 3);
    const colorInner = new THREE.Color(0xff2200);
    const colorMid = new THREE.Color(0xff0055);
    const colorOuter = new THREE.Color(0x220033);

    for (let i = 0; i < particleCount; i++) {
      const radius = 6.2 + Math.pow(Math.random(), 2) * 18;
      const theta = Math.random() * Math.PI * 2;
      const heightSpread = (Math.random() - 0.5) * (1.0 * (radius / 12));

      posArray[i * 3] = Math.cos(theta) * radius;
      posArray[i * 3 + 1] = heightSpread;
      posArray[i * 3 + 2] = Math.sin(theta) * radius;

      const t = (radius - 6.2) / 18;
      const particleColor = t < 0.4 ? colorInner.clone().lerp(colorMid, t / 0.4) : colorMid.clone().lerp(colorOuter, (t - 0.4) / 0.6);
      colorArray[i * 3] = particleColor.r;
      colorArray[i * 3 + 1] = particleColor.g;
      colorArray[i * 3 + 2] = particleColor.b;
    }

    const particlesGeo = new THREE.BufferGeometry();
    particlesGeo.setAttribute("position", new THREE.BufferAttribute(posArray, 3));
    particlesGeo.setAttribute("color", new THREE.BufferAttribute(colorArray, 3));

    const particlesMat = new THREE.PointsMaterial({
      size: 0.16,
      vertexColors: true,
      transparent: true,
      opacity: 0.9,
      blending: THREE.AdditiveBlending,
    });

    const accretionDisk = new THREE.Points(particlesGeo, particlesMat);
    accretionDisk.rotation.x = 0.35;
    scene.add(accretionDisk);

    let animId: number;
    const clock = new THREE.Clock();

    const animate = () => {
      animId = requestAnimationFrame(animate);
      const elapsed = clock.getElapsedTime();
      accretionDisk.rotation.y = elapsed * 0.4;
      photonRing.rotation.z = -elapsed * 0.25;
      singularityCore.rotation.y = -elapsed * 0.7;
      const scale = 1 + Math.sin(elapsed * 3.5) * 0.05;
      singularityCore.scale.set(scale, scale, scale);
      camera.position.set(0, 0, 30);
      camera.lookAt(0, 0, 0);
      renderer.render(scene, camera);
    };
    animate();

    const handleResize = () => {
      camera.aspect = window.innerWidth / window.innerHeight;
      camera.updateProjectionMatrix();
      renderer.setSize(window.innerWidth, window.innerHeight);
    };
    window.addEventListener("resize", handleResize);

    return () => {
      cancelAnimationFrame(animId);
      window.removeEventListener("resize", handleResize);
      renderer.dispose();
      particlesGeo.dispose();
      coreGeo.dispose();
      if (container.contains(renderer.domElement)) container.removeChild(renderer.domElement);
    };
  }, []);

  return (
    <div
      ref={mountRef}
      style={{
        position: "fixed",
        top: 0,
        left: 0,
        width: "100vw",
        height: "100vh",
        zIndex: 0,
        background: "radial-gradient(circle at center, #05000a 0%, #000000 100%)",
      }}
    />
  );
}

export default function JARVISOrb() {
  const containerRef = useRef<HTMLDivElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const overlayRef = useRef<HTMLCanvasElement>(null);
  const sceneRef = useRef<OrbSceneApi | null>(null);
  const trackerRef = useRef<HandTracker | null>(null);

  const [isMounted, setIsMounted] = useState(false);
  const [camera, setCamera] = useState<CameraState>("off");
  const [status, setStatus] = useState<TrackerStatus>({ hands: 0, mode: "idle" });
  const [error, setError] = useState<string | null>(null);

  const [isSystemOnline, setIsSystemOnline] = useState(true);
  const [stankMode, setStankMode] = useState(false);
  const [agentMode, setAgentMode] = useState<AgentMode>("orchestrator");
  const [modelMode, setModelMode] = useState<"auto" | "fast" | "smart">("auto");

  const [telemetry, setTelemetry] = useState<TelemetryMetrics>({
    latency_ms: 0,
    tokens_per_sec: 0,
    estimated_watts: 14.2,
    energy_joules: 0,
    gflops: 0,
    agent_used: "orchestrator",
  });

  const [isCallActive, setIsCallActive] = useState(false);
  const isCallActiveRef = useRef(false);
  const isSpeakingRef = useRef(false);

  const [promptInput, setPromptInput] = useState("");
  const [isListeningMic, setIsListeningMic] = useState(false);
  const [transcript, setTranscript] = useState("");
  const [jessicaReply, setJessicaReply] = useState("OPENJARVIS + J.E.S.S.I.C.A. READY");
  const [generatedImageUrl, setGeneratedImageUrl] = useState<string | null>(null);
  const [voiceStatus, setVoiceStatus] = useState("");

  const callRecognitionRef = useRef<any>(null);
  const currentAudioRef = useRef<HTMLAudioElement | null>(null);

  const speakResult = useCallback(async (text: string, onEnd?: () => void) => {
    window.speechSynthesis?.cancel();
    currentAudioRef.current?.pause();
    currentAudioRef.current = null;
    let audioUrl: string | null = null;

    try {
      const response = await apiFetch(`${API_BASE}/api/tts`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      });
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.error || data.detail || `Voice service failed (${response.status}).`);
      }

      const audio = new Audio();
      audioUrl = URL.createObjectURL(await response.blob());
      audio.src = audioUrl;
      currentAudioRef.current = audio;
      await applyRobotFx(audio);
      await new Promise<void>((resolve, reject) => {
        audio.onended = () => resolve();
        audio.onerror = () => reject(new Error("Voice audio playback failed."));
        audio.play().catch(reject);
      });
      setVoiceStatus("VOICE: SYNTHETIC");
    } catch (error) {
      const message = error instanceof Error ? error.message : "Voice service is unavailable.";
      setVoiceStatus(`VOICE FALLBACK: ${message}`);
      speakInBrowser(text, onEnd);
      return;
    } finally {
      if (audioUrl) URL.revokeObjectURL(audioUrl);
      currentAudioRef.current = null;
    }

    onEnd?.();
  }, []);

  useEffect(() => {
    setIsMounted(true);
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.onvoiceschanged = () => {
        window.speechSynthesis.getVoices();
      };
    }
  }, []);

  useEffect(() => { isCallActiveRef.current = isCallActive; }, [isCallActive]);

  useEffect(() => {
    if (!isMounted || stankMode || !isSystemOnline) return;
    const container = containerRef.current;
    if (!container) return;
    const scene = createOrbScene(container);
    sceneRef.current = scene;
    return () => {
      trackerRef.current?.stop();
      trackerRef.current = null;
      scene.dispose();
      sceneRef.current = null;
    };
  }, [isMounted, stankMode, isSystemOnline]);

  // Command Execution Pipeline
  const executeCommand = useCallback(
    async (commandText: string, overrideAgent?: AgentMode) => {
      if (!commandText.trim()) return;
      

      const selectedAgent = overrideAgent || agentMode;
      setTranscript(`QUERY [${selectedAgent.toUpperCase()}]: "${commandText}"`);
      setJessicaReply("PROCESSING ON-DEVICE AGENT...");
      setGeneratedImageUrl(null);

      const lowerCmd = commandText.toLowerCase();
      if (lowerCmd.includes("activate vyuh") || lowerCmd.includes("open vyuh")) {
        window.open("https://vyuh-threat-detection.vercel.app/", "_blank");
      }
      if (lowerCmd.includes("activate view") || lowerCmd.includes("open vyuh")) {
        window.open("https://vyuh-threat-detection.vercel.app/", "_blank");
      }
      if (lowerCmd.includes("go offline") || lowerCmd.includes("sleep mode")) setIsSystemOnline(false);
      else if (lowerCmd.includes("wake up") || lowerCmd.includes("go online")) setIsSystemOnline(true);

      let targetStankMode = stankMode;
      if (lowerCmd.includes("stank mode on") || lowerCmd.includes("activate stank")) {
        targetStankMode = true;
        setStankMode(true);
      } else if (lowerCmd.includes("stank mode off") || lowerCmd.includes("deactivate stank")) {
        targetStankMode = false;
        setStankMode(false);
      }

      try {
        const res = await apiFetch(`${API_BASE}/api/command`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            command: commandText,
            is_online: isSystemOnline,
            stank_mode: targetStankMode,
            agent_mode: selectedAgent,
            model_mode: modelMode,
          }),
        });

        const data = await res.json();
        if (!res.ok) {
          throw new Error(data.error || data.detail || `Backend request failed (${res.status}).`);
        }
        const finalReply = data.response || "Command executed.";
        setJessicaReply(finalReply);
        void speakResult(finalReply);

        if (data.telemetry) setTelemetry(data.telemetry);
        if (data.image_url) setGeneratedImageUrl(data.image_url);
        if (data.is_system_online !== undefined) setIsSystemOnline(data.is_system_online);
        if (data.stank_mode_active !== undefined) setStankMode(data.stank_mode_active);
      } catch (err) {
        const errMsg = err instanceof Error ? `ERROR: ${err.message}` : "ERROR: Backend port 5000 unreachable.";
        setJessicaReply(errMsg);
      }
    },
    [isSystemOnline, stankMode, agentMode, modelMode, speakResult]
  );
  
  // Trigger DSPy Trace Self-Optimization
  const triggerTraceOptimization = useCallback(async () => {
    setTranscript("SYSTEM ACTION: Optimizing Skills from Local Trace History (DSPy)...");
    setJessicaReply("ANALYZING SQLITE TRACES...");
    try {
      const res = await apiFetch(`${API_BASE}/api/optimize`, { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || data.detail || `Optimization failed (${res.status}).`);
      setJessicaReply(data.response);
      if (data.telemetry) setTelemetry(data.telemetry);
      void speakResult(data.response);
    } catch (error) {
      setJessicaReply(error instanceof Error ? error.message : "Optimization endpoint unreachable.");
    }
  }, [speakResult]);

  // Cycle model routing: AUTO (router) -> FAST (qwen 0.5b) -> SMART (qwen 1.5b)
  const cycleModelMode = useCallback(async () => {
    const next = modelMode === "auto" ? "fast" : modelMode === "fast" ? "smart" : "auto";
    setModelMode(next);
    try {
      await apiFetch(`${API_BASE}/api/models`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: next }),
      });
    } catch {
      /* backend unreachable; every command also carries model_mode */
    }
  }, [modelMode]);

  // Single-Shot Microphone Handler
  const startMicListening = useCallback(() => {
    if (typeof window === "undefined") return;
    const SpeechRecognition = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SpeechRecognition) return;

    const recognition = new SpeechRecognition();
    recognition.continuous = false;
    recognition.interimResults = false;
    recognition.lang = "en-IN";

    recognition.onstart = () => setIsListeningMic(true);
    recognition.onresult = (event: any) => {
      setIsListeningMic(false);
      executeCommand(event.results[0][0].transcript);
    };
    recognition.onerror = () => setIsListeningMic(false);
    recognition.onend = () => setIsListeningMic(false);
    try { recognition.start(); } catch { setIsListeningMic(false); }
  }, [executeCommand]);

  // Free Live AI Call
  const toggleFreeLiveCall = useCallback(() => {
    if (typeof window === "undefined") return;

    if (isCallActive) {
      isCallActiveRef.current = false;
      isSpeakingRef.current = false;
      if (callRecognitionRef.current) {
        try { callRecognitionRef.current.abort(); } catch {}
        callRecognitionRef.current = null;
      }
      if (currentAudioRef.current) {
        currentAudioRef.current.pause();
        currentAudioRef.current = null;
      }
      setIsCallActive(false);
      setJessicaReply("CALL DISCONNECTED");
      return;
    }

    const SpeechRecognition = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SpeechRecognition) {
      alert("Speech Recognition not supported in this browser.");
      return;
    }

    const recognition = new SpeechRecognition();
    recognition.continuous = true;
    recognition.interimResults = false;
    recognition.lang = "en-IN";

    callRecognitionRef.current = recognition;
    setIsCallActive(true);
    isCallActiveRef.current = true;
    setIsSystemOnline(true);
    setJessicaReply("📞 LIVE AI CALL CONNECTED (ECHO SUPPRESSION ACTIVE)");

    recognition.onresult = async (event: any) => {
      if (isSpeakingRef.current) return;
      const userUtterance = event.results[event.results.length - 1][0].transcript;
      if (!userUtterance.trim()) return;

      setTranscript(`YOU (CALL): "${userUtterance}"`);
      setJessicaReply("J.E.S.S.I.C.A. IS THINKING...");

      isSpeakingRef.current = true;
      try { recognition.abort(); } catch {}

      try {
        const res = await apiFetch(`${API_BASE}/api/call_free`, {
          
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ prompt: userUtterance }),
        });
        const data = await res.json();
        if (!res.ok) {
          throw new Error(data.error || data.detail || `Live call failed (${res.status}).`);
        }
        setJessicaReply(data.reply);
        if (data.telemetry) setTelemetry(data.telemetry);
        const restartMic = () => {
          setTimeout(() => {
            isSpeakingRef.current = false;
            if (isCallActiveRef.current) {
              try { recognition.start(); } catch {}
            }
          }, 300);
        };
        await speakResult(data.reply, restartMic);
        if (!isSpeakingRef.current) {
          isSpeakingRef.current = false;
        }
      } catch (err) {
        setJessicaReply(err instanceof Error ? err.message : "Live call failed.");
        isSpeakingRef.current = false;
        if (isCallActiveRef.current) {
          try { recognition.start(); } catch {}
        }
      }
    };

    recognition.onerror = () => {
      if (isCallActiveRef.current && !isSpeakingRef.current) {
        try { recognition.start(); } catch {}
      }
    };

    recognition.onend = () => {
      if (isCallActiveRef.current && !isSpeakingRef.current) {
        try { recognition.start(); } catch {}
      }
    };

    try { recognition.start(); } catch {}
  }, [isCallActive, speakResult]);

  const handlePromptSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!promptInput.trim()) return;
    executeCommand(promptInput);
    setPromptInput("");
  };

  const stopGestures = useCallback(() => {
    trackerRef.current?.stop();
    trackerRef.current = null;
    setCamera("off");
    setStatus({ hands: 0, mode: "idle" });
  }, []);

  const startGestures = useCallback(async () => {
    const video = videoRef.current;
    const overlay = overlayRef.current;
    if (!video || !overlay || trackerRef.current) return;

    setCamera("starting");
    setError(null);

    const tracker = new HandTracker(video, overlay, {
      onRotate: (dt, dp) => sceneRef.current?.rotateBy(dt, dp),
      onZoom: (factor) => sceneRef.current?.zoomBy(factor),
      onStatus: setStatus,
    });
    trackerRef.current = tracker;

    try {
      await tracker.start();
      setCamera("on");
    } catch (err) {
      trackerRef.current = null;
      tracker.stop();
      setCamera("error");
      setError("TRACKING INIT FAILED");
    }
  }, []);

  const toggleGestures = useCallback(() => {
    if (trackerRef.current) stopGestures();
    else void startGestures();
  }, [startGestures, stopGestures]);

  if (!isMounted) return null;

  const cameraOn = camera === "on";
  const themeColor = !isSystemOnline ? "#ffaa00" : stankMode ? "#ff2200" : "#00e5ff";
  const themeBorder = !isSystemOnline ? "#774400" : stankMode ? "#ff0044" : "#0088ff";

  return (
    <>
      {isSystemOnline ? (
        stankMode ? <BlackHoleView /> : <div ref={containerRef} className="orb-root" />
      ) : (
        <div
          style={{
            position: "fixed",
            top: 0,
            left: 0,
            width: "100vw",
            height: "100vh",
            background: "radial-gradient(circle at center, #110800 0%, #000000 100%)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            flexDirection: "column",
            zIndex: 0,
          }}
        >
          <div style={{ fontSize: "64px", opacity: 0.3, marginBottom: "16px" }}>💤</div>
          <div style={{ color: "#ffaa00", fontFamily: "monospace", fontSize: "20px", letterSpacing: "4px" }}>
            [ SYSTEM STANDBY / OFFLINE ]
          </div>
        </div>
      )}

      <div className="overlay-vignette" />
      <div className="overlay-grain" />
      <div className="overlay-scanlines" />

      {/* Header Title */}
      <div className="hud hud-title" style={{ color: themeColor, textShadow: `0 0 14px ${themeColor}` }}>
        {!isSystemOnline 
          ? "J . E . S . S . I . C . A . [ OFFLINE ]" 
          : stankMode 
          ? "⚠ S . T . A . N . K .  M O D E // SEC_OPS_CORE ⚠" 
          : "J . E . S . S . I . C . A . // OPENJARVIS CORE"}
      </div>

      {/* OpenJarvis "Intelligence Per Watt" Telemetry Bar */}
      <div
        style={{
          position: "fixed",
          top: "42px",
          left: "40px",
          display: "flex",
          gap: "14px",
          alignItems: "center",
          background: "rgba(5, 12, 24, 0.8)",
          border: `1px solid ${themeBorder}`,
          padding: "5px 12px",
          borderRadius: "6px",
          fontFamily: "monospace",
          fontSize: "11px",
          color: "#a0c0e0",
          zIndex: 15,
        }}
      >
        <span style={{ display: "flex", alignItems: "center", gap: "4px", color: themeColor }}>
          <Cpu size={12} /> AGENT: {telemetry.agent_used.toUpperCase()}{telemetry.model ? ` · ${telemetry.model}` : ""}
        </span>
        <span style={{ display: "flex", alignItems: "center", gap: "4px" }}>
          <Activity size={12} /> {telemetry.tokens_per_sec} tok/s ({telemetry.latency_ms} ms)
        </span>
        <span style={{ display: "flex", alignItems: "center", gap: "4px", color: "#00ff88" }}>
          <Zap size={12} /> {telemetry.estimated_watts}W · {telemetry.energy_joules}J · {telemetry.gflops} GFLOP/s
        </span>
      </div>

      {/* Main Response & Agent Output Box */}
      <div
        style={{
          position: "fixed",
          top: "82px",
          left: "40px",
          color: themeColor,
          fontFamily: "monospace",
          fontSize: "14px",
          maxWidth: "540px",
          maxHeight: "62vh",
          overflowY: "auto",
          background: !isSystemOnline ? "rgba(20, 10, 0, 0.85)" : stankMode ? "rgba(30, 0, 10, 0.85)" : "rgba(5, 15, 30, 0.78)",
          padding: "16px 20px",
          borderRadius: "8px",
          border: `1px solid ${themeBorder}`,
          zIndex: 10,
        }}
      >
        <div style={{ color: !isSystemOnline ? "#ffcc66" : stankMode ? "#ff8899" : "#88ccff", marginBottom: "8px", fontSize: "12px" }}>
          {transcript || (stankMode ? "STANK SEC_OPS: Ready for vulnerability review or security audit." : "Select an OpenJarvis Agent preset or enter any prompt.")}
        </div>
        {voiceStatus && (
          <div role="status" style={{ color: voiceStatus.startsWith("VOICE FALLBACK") ? "#ffcc66" : "#7fffd4", marginBottom: "8px", fontSize: "11px" }}>
            {voiceStatus}
          </div>
        )}

        {generatedImageUrl && (
          <div style={{ margin: "12px 0", borderRadius: "8px", overflow: "hidden", border: `1px solid ${themeBorder}` }}>
            <div style={{ display: "flex", alignItems: "center", gap: "6px", padding: "6px 10px", background: "rgba(0,0,0,0.6)", fontSize: "11px" }}>
              <ImageIcon size={14} /> GENERATED IMAGE MATRIX
            </div>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={generatedImageUrl} alt="AI Art Output" style={{ width: "100%", maxHeight: "300px", objectFit: "cover", display: "block" }} />
          </div>
        )}

        <ReactMarkdown
          components={{
            code({ node, className, children, ...props }) {
              const match = /language-(\w+)/.exec(className || "");
              const isInline = !match && !String(children).includes("\n");
              return !isInline ? (
                <CodeBlock language={match ? match[1] : ""} value={String(children).replace(/\n$/, "")} />
              ) : (
                <code style={{ background: "rgba(255,255,255,0.1)", padding: "2px 5px", borderRadius: "4px" }} {...props}>
                  {children}
                </code>
              );
            },
          }}
        >
          {jessicaReply}
        </ReactMarkdown>
      </div>

      {/* OpenJarvis Agent Selector + Prompt Terminal */}
      <div style={{ position: "fixed", bottom: "30px", left: "50%", transform: "translateX(-50%)", width: "92%", maxWidth: "680px", zIndex: 20 }}>
        {/* Agent Preset Pills */}
        <div style={{ display: "flex", gap: "6px", marginBottom: "8px", flexWrap: "wrap", justifyContent: "center" }}>
          {(
            [
              { id: "orchestrator", label: "🧠 Orchestrator" },
              { id: "native_react", label: "🔄 ReAct Loop" },
              { id: "code_assistant", label: "💻 CodeAct Sandbox" },
              { id: "deep_research", label: "📚 Deep Research" },
              { id: "live_web", label: "🌐 Live Web" },
              { id: "morning_digest", label: "🌅 Morning Digest" },
            ] as { id: AgentMode; label: string }[]
          ).map((preset) => (
            <button
              key={preset.id}
              type="button"
              onClick={() => {
                setAgentMode(preset.id);
                if (preset.id === "morning_digest") {
                  executeCommand("morning digest", "morning_digest");
                }
              }}
              style={{
                background: agentMode === preset.id ? themeColor : "rgba(5, 15, 30, 0.85)",
                color: agentMode === preset.id ? "#000" : themeColor,
                border: `1px solid ${themeBorder}`,
                padding: "4px 10px",
                borderRadius: "4px",
                fontSize: "11px",
                fontFamily: "monospace",
                fontWeight: agentMode === preset.id ? "bold" : "normal",
                cursor: "pointer",
              }}
            >
              {preset.label}
            </button>
          ))}
        </div>

        <form
          onSubmit={handlePromptSubmit}
          style={{
            display: "flex",
            gap: "10px",
            background: "rgba(5, 15, 30, 0.88)",
            border: `1px solid ${themeBorder}`,
            padding: "8px 12px",
            borderRadius: "8px",
          }}
        >
          <input
            type="text"
            value={promptInput}
            onChange={(e) => setPromptInput(e.target.value)}
            placeholder={
              stankMode
                ? "Audit code, check vulnerabilities, or run security analysis..."
                : `Ask [${agentMode}] in Hindi, Hinglish, or English...`
            }
            style={{ flex: 1, background: "transparent", border: "none", outline: "none", color: "#ffffff", fontFamily: "monospace", fontSize: "14px" }}
          />
          <button type="submit" style={{ background: themeColor, color: "#000", border: "none", padding: "6px 16px", borderRadius: "4px", fontWeight: "bold", cursor: "pointer", fontFamily: "monospace" }}>
            EXEC
          </button>
        </form>
      </div>

      {/* Control HUD Side Panel */}
      <div className="hud hud-controls">
        <div className={`camera-panel${cameraOn ? " visible" : ""}`}>
          <video ref={videoRef} muted playsInline className="camera-video" />
          <canvas ref={overlayRef} width={208} height={156} className="camera-overlay" />
          <div className="camera-status">{status.hands > 0 ? `${status.hands} HANDS · ${MODE_LABEL[status.mode]}` : "SHOW HANDS"}</div>
        </div>

        {error && <div className="hud-error">{error}</div>}

        <div className="hud-row" style={{ marginBottom: "8px" }}>
          <button type="button" className="hud-btn" style={{ borderColor: "#ffaa00", color: "#ffaa00" }} onClick={() => executeCommand(isSystemOnline ? "go offline" : "wake up")}>
            {isSystemOnline ? "🌙 GO OFFLINE" : "⚡ WAKE UP"}
          </button>
        </div>

        <div className="hud-row" style={{ marginBottom: "8px" }}>
          <button type="button" className="hud-btn" style={{ borderColor: "#00ff66", color: isCallActive ? "#000" : "#00ff66", backgroundColor: isCallActive ? "#00ff66" : "transparent" }} onClick={toggleFreeLiveCall}>
            {isCallActive ? "🔴 END CALL" : "📞 FREE AI CALL"}
          </button>
        </div>

        <div className="hud-row" style={{ marginBottom: "8px" }}>
          <button type="button" className="hud-btn" style={{ borderColor: "#ff0033", color: "#ff3355" }} onClick={() => setStankMode(!stankMode)}>
            {stankMode ? "◼ STANK ON" : "⚙ STANK MODE"}
          </button>
        </div>

        <div className="hud-row" style={{ marginBottom: "8px" }}>
          <button type="button" className="hud-btn" style={{ borderColor: "#a855f7", color: "#c084fc", display: "flex", alignItems: "center", gap: "4px", justifyContent: "center" }} onClick={triggerTraceOptimization}>
            <Sparkles size={13} /> OPTIMIZE SKILLS
          </button>
        </div>

        <div className="hud-row" style={{ marginBottom: "8px" }}>
          <button type="button" className="hud-btn" style={{ borderColor: "#facc15", color: "#facc15", display: "flex", alignItems: "center", gap: "4px", justifyContent: "center" }} onClick={cycleModelMode}>
            <Zap size={13} /> MODEL: {modelMode.toUpperCase()}
          </button>
        </div>

        <div className="hud-row" style={{ marginBottom: "8px" }}>
          <button type="button" className="hud-btn" style={{ borderColor: themeBorder, color: themeColor }} onClick={startMicListening}>
            {isListeningMic ? "LISTENING..." : "🎙️ LISTEN (MIC)"}
          </button>
        </div>

        {isSystemOnline && !stankMode && (
          <div className="hud-row">
            <button type="button" className="hud-btn" onClick={toggleGestures}>{cameraOn ? "GESTURES ON" : "GESTURES OFF"}</button>
          </div>
        )}
      </div>
    </>
  );
}