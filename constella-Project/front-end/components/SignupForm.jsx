"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import {
  CheckCircle2,
  Eye,
  EyeOff,
  FileText,
  Sparkles,
  UploadCloud,
} from "lucide-react";
import { apiClient } from "../lib/apiClient";
import { persistUserSession, syncCurrentUserProfile } from "../lib/auth-client";
import { isProjectManager } from "../lib/permissions";
import { safeLocalStorageSet } from "../lib/storage";

const QUESTIONS_PER_PAGE = 3;
const OTP_LENGTH = 6;

const WORK_STYLE_QUESTIONS = [
  {
    id: "q1",
    dimension: "collaboration",
    text: "When my work depends on several people, I prefer aligning early rather than waiting until my part is nearly complete.",
  },
  {
    id: "q2",
    dimension: "collaboration",
    text: "If my responsibilities are already clear, I prefer to work independently and keep coordination to a minimum.",
  },
  {
    id: "q3",
    dimension: "collaboration",
    text: "When my work could delay someone else, I proactively share updates before it becomes a blocker.",
  },
  {
    id: "q4",
    dimension: "meeting_comfort",
    text: "When requirements are unclear, a live discussion usually helps me unblock faster than waiting on written updates.",
  },
  {
    id: "q5",
    dimension: "meeting_comfort",
    text: "A week with several recurring meetings usually leaves me with too little time for productive execution.",
  },
  {
    id: "q6",
    dimension: "meeting_comfort",
    text: "In a live meeting, I am comfortable explaining progress, tradeoffs, and risks even when others challenge my approach.",
  },
  {
    id: "q7",
    dimension: "async_preference",
    text: "For non-urgent coordination, I prefer sharing written updates that teammates can review on their own time.",
  },
  {
    id: "q8",
    dimension: "async_preference",
    text: "Even for straightforward updates, I would usually rather jump on a quick call than document the key points in writing.",
  },
  {
    id: "q9",
    dimension: "async_preference",
    text: "After a discussion, I rely on written decisions and action items to stay aligned over time.",
  },
  {
    id: "q10",
    dimension: "structure_preference",
    text: "I perform best when priorities, deadlines, and success criteria are defined before execution starts.",
  },
  {
    id: "q11",
    dimension: "structure_preference",
    text: "I enjoy working in environments where priorities shift quickly and the plan is expected to evolve as we go.",
  },
  {
    id: "q12",
    dimension: "structure_preference",
    text: "Before starting a task, I prefer having a clear process, scope, or checklist to work from.",
  },
  {
    id: "q13",
    dimension: "ownership",
    text: "I am comfortable being directly accountable for the outcome of a deliverable, not just for completing my assigned part.",
  },
  {
    id: "q14",
    dimension: "ownership",
    text: "I prefer work where direction, tradeoffs, and final decisions are mostly handled by someone else.",
  },
  {
    id: "q15",
    dimension: "ownership",
    text: "When I notice an important gap in my area, I tend to take initiative to address it without waiting to be asked.",
  },
  {
    id: "q16",
    dimension: "deep_focus",
    text: "My highest-quality work usually depends on uninterrupted blocks of time for concentrated thinking.",
  },
  {
    id: "q17",
    dimension: "deep_focus",
    text: "Frequent switching across messages, meetings, and tasks usually has little effect on the quality of my output.",
  },
  {
    id: "q18",
    dimension: "deep_focus",
    text: "I prefer to cluster meetings and ad-hoc requests so the remaining time can be used for focused work.",
  },
  {
    id: "q19",
    dimension: "ambiguity_tolerance",
    text: "When a task begins with incomplete requirements, I can still make useful progress without waiting for full clarity.",
  },
  {
    id: "q20",
    dimension: "ambiguity_tolerance",
    text: "If priorities are not fully defined, I usually prefer to pause until the scope is clarified.",
  },
  {
    id: "q21",
    dimension: "ambiguity_tolerance",
    text: "In early-stage work, I am comfortable testing assumptions and refining the approach as new information appears.",
  },
  {
    id: "q22",
    dimension: "feedback_receptiveness",
    text: "When I receive constructive feedback, I usually adapt my approach without taking it personally.",
  },
  {
    id: "q23",
    dimension: "feedback_receptiveness",
    text: "If my work is challenged, I tend to stick with my original approach unless the issue is very serious.",
  },
  {
    id: "q24",
    dimension: "feedback_receptiveness",
    text: "I find fast iteration easier when feedback is direct and specific.",
  },
  {
    id: "q25",
    dimension: "conflict_handling",
    text: "When I disagree with a decision that affects the work, I usually raise the issue early and directly.",
  },
  {
    id: "q26",
    dimension: "conflict_handling",
    text: "I often avoid surfacing disagreement unless someone asks me directly.",
  },
  {
    id: "q27",
    dimension: "conflict_handling",
    text: "I can discuss tradeoffs firmly while still keeping the conversation constructive.",
  },
  {
    id: "q28",
    dimension: "autonomy_preference",
    text: "I work best when I have discretion over how to approach the task once goals are clear.",
  },
  {
    id: "q29",
    dimension: "autonomy_preference",
    text: "I prefer close direction on day-to-day execution, even after expectations are clear.",
  },
  {
    id: "q30",
    dimension: "autonomy_preference",
    text: "I am comfortable making routine execution decisions without checking in at every step.",
  },
  {
    id: "q31",
    dimension: "pace_preference",
    text: "I am energized by fast-moving work cycles with frequent deadlines and visible progress.",
  },
  {
    id: "q32",
    dimension: "pace_preference",
    text: "I usually do better with a steadier pace than with repeated short-turnaround cycles.",
  },
  {
    id: "q33",
    dimension: "pace_preference",
    text: "When priorities shift quickly, I can usually reorient without losing momentum.",
  },
];

const LIKERT_OPTIONS = [
  { value: 1, label: "Strongly disagree" },
  { value: 2, label: "Disagree" },
  { value: 3, label: "Neutral" },
  { value: 4, label: "Agree" },
  { value: 5, label: "Strongly agree" },
];

const SKILL_CATEGORIES = [
  {
    key: "core_hard_skills",
    title: "Hard skills",
    placeholder: "Add hard skill",
    empty: "No hard skills yet.",
  },
  {
    key: "core_soft_skills",
    title: "Soft skills",
    placeholder: "Add soft skill",
    empty: "No soft skills yet.",
  },
  {
    key: "core_tools_and_tech",
    title: "Tools and tech",
    placeholder: "Add tool or tech",
    empty: "No tools or tech yet.",
  },
  {
    key: "core_languages",
    title: "Languages",
    placeholder: "Add language",
    empty: "No languages yet.",
  },
];

const SKILL_CATEGORY_KEYS = SKILL_CATEGORIES.map((category) => category.key);

function createEmptySkillGroups() {
  return SKILL_CATEGORY_KEYS.reduce((groups, key) => {
    groups[key] = [];
    return groups;
  }, {});
}

function createEmptySkillInputs() {
  return SKILL_CATEGORY_KEYS.reduce((inputs, key) => {
    inputs[key] = "";
    return inputs;
  }, {});
}

function buildSkillGroupsFromSummary(summary = {}) {
  return SKILL_CATEGORY_KEYS.reduce((groups, key) => {
    groups[key] = uniqueSkillsByName(summary?.[key] || []);
    return groups;
  }, {});
}

function buildFallbackSkillGroups(skills = []) {
  const groups = createEmptySkillGroups();
  groups.core_hard_skills = uniqueSkillsByName(skills);
  return groups;
}

function flattenSkillGroups(groups) {
  return uniqueSkillsByName(
    SKILL_CATEGORY_KEYS.flatMap((key) => groups?.[key] || [])
  );
}

function chunkQuestions(questions) {
  const pages = [];
  for (let index = 0; index < questions.length; index += QUESTIONS_PER_PAGE) {
    pages.push(questions.slice(index, index + QUESTIONS_PER_PAGE));
  }
  return pages;
}

function skillName(skill) {
  if (typeof skill === "string") return skill.trim();
  if (skill && typeof skill === "object") return String(skill.name || "").trim();
  return "";
}

function uniqueSkillsByName(items) {
  const unique = new Map();
  (items || []).forEach((skill) => {
    const name = skillName(skill);
    if (!name) return;
    const key = name.toLowerCase();
    const existing = unique.get(key);
    if (!existing || (typeof existing === "string" && typeof skill === "object")) {
      unique.set(key, skill);
    }
  });
  return Array.from(unique.values());
}

export default function SignupForm({
  className = "",
  step: externalStep,
  setStep: externalSetStep,
}) {
  const router = useRouter();
  const [internalStep, setInternalStep] = useState(1);
  const step = externalStep ?? internalStep;
  const setStep = externalSetStep ?? setInternalStep;

  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [responses, setResponses] = useState({});
  const [questionPage, setQuestionPage] = useState(0);
  const [cvFile, setCvFile] = useState(null);
  const [dragActive, setDragActive] = useState(false);
  const [cvLoading, setCvLoading] = useState(false);
  const [saveLoading, setSaveLoading] = useState(false);
  const [skillsSaved, setSkillsSaved] = useState(false);
  const [manualGroups, setManualGroups] = useState(() => createEmptySkillGroups());
  const [extractedGroups, setExtractedGroups] = useState(() => createEmptySkillGroups());
  const [skillInputs, setSkillInputs] = useState(() => createEmptySkillInputs());
  const [loading, setLoading] = useState(false);
  const [accountCreated, setAccountCreated] = useState(false);
  const [assessmentSaved, setAssessmentSaved] = useState(false);
  const [showVerificationModal, setShowVerificationModal] = useState(false);
  const [verificationId, setVerificationId] = useState("");
  const [verificationCode, setVerificationCode] = useState(() =>
    Array(OTP_LENGTH).fill("")
  );
  const [verificationLoading, setVerificationLoading] = useState(false);
  const [resendLoading, setResendLoading] = useState(false);
  const [resendCooldownSec, setResendCooldownSec] = useState(0);
  const [message, setMessage] = useState("");
  const [isError, setIsError] = useState(false);
  const otpInputsRef = useRef([]);
  const cvExtractRequestIdRef = useRef(0);
  const cvExtractAbortRef = useRef(null);
  const saveSkillsRequestIdRef = useRef(0);
  const skillProfileVersionRef = useRef(0);
  const isMountedRef = useRef(true);

  const questionPages = useMemo(() => chunkQuestions(WORK_STYLE_QUESTIONS), []);
  const currentQuestions = questionPages[questionPage] || [];
  const answeredCount = WORK_STYLE_QUESTIONS.filter(
    (question) => responses[question.id]
  ).length;
  const assessmentProgress = Math.round(
    (answeredCount / WORK_STYLE_QUESTIONS.length) * 100
  );
  const currentPageComplete = currentQuestions.every(
    (question) => responses[question.id]
  );
  const isLastQuestionPage = questionPage === questionPages.length - 1;
  const skillsByCategory = useMemo(
    () =>
      SKILL_CATEGORY_KEYS.reduce((groups, key) => {
        groups[key] = uniqueSkillsByName([
          ...(extractedGroups[key] || []),
          ...(manualGroups[key] || []),
        ]);
        return groups;
      }, {}),
    [extractedGroups, manualGroups]
  );
  const currentSkills = useMemo(
    () => flattenSkillGroups(skillsByCategory),
    [skillsByCategory]
  );
  const currentSkillNames = useMemo(
    () => currentSkills.map(skillName).filter(Boolean),
    [currentSkills]
  );
  const currentSkillCount = SKILL_CATEGORY_KEYS.reduce(
    (total, key) => total + (skillsByCategory[key]?.length || 0),
    0
  );

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
      cvExtractAbortRef.current?.abort();
    };
  }, []);

  function setFeedback(nextMessage, nextIsError = false) {
    setMessage(nextMessage);
    setIsError(nextIsError);
  }

  function validateAccountStep() {
    const trimmedName = name.trim();
    const trimmedEmail = email.trim();

    if (!trimmedName) {
      setFeedback("Name is required.", true);
      return false;
    }
    if (!trimmedEmail || !trimmedEmail.includes("@") || !/\.[a-zA-Z]{2,}$/.test(trimmedEmail)) {
      setFeedback("Enter a valid email address.", true);
      return false;
    }
    if (password.length < 6) {
      setFeedback("Password must be at least 6 characters.", true);
      return false;
    }
    if (password !== confirmPassword) {
      setFeedback("Passwords do not match.", true);
      return false;
    }

    setFeedback("");
    return true;
  }

  function handleStartAssessment(event) {
    event.preventDefault();
    if (!validateAccountStep()) return;
    sendSignupVerification();
  }

  function handleAnswer(questionId, value) {
    const nextResponses = { ...responses, [questionId]: value };
    setResponses(nextResponses);
    setFeedback("");

    const lastQuestion = currentQuestions[currentQuestions.length - 1];
    const pageCompleteAfterAnswer = currentQuestions.every(
      (question) => nextResponses[question.id]
    );

    if (
      lastQuestion?.id === questionId &&
      pageCompleteAfterAnswer &&
      !isLastQuestionPage
    ) {
      window.setTimeout(() => {
        setQuestionPage((page) => Math.min(page + 1, questionPages.length - 1));
      }, 220);
    }
  }

  function goToNextQuestionPage() {
    if (!currentPageComplete) {
      setFeedback("Answer all questions on this page before continuing.", true);
      return;
    }
    setQuestionPage((page) => Math.min(page + 1, questionPages.length - 1));
    setFeedback("");
  }

  function goToPreviousQuestionPage() {
    setQuestionPage((page) => Math.max(page - 1, 0));
    setFeedback("");
  }

  useEffect(() => {
    if (resendCooldownSec <= 0) return undefined;
    const timer = window.setInterval(() => {
      setResendCooldownSec((current) => (current > 1 ? current - 1 : 0));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [resendCooldownSec]);

  function extractCooldownSeconds(text) {
    const matched = String(text || "").match(/(\d+)\s*seconds?/i);
    return matched ? Number(matched[1]) || 0 : 0;
  }

  function focusOtpIndex(index) {
    const node = otpInputsRef.current[index];
    if (node) {
      node.focus();
      node.select?.();
    }
  }

  function applyOtpDigits(startIndex, digits) {
    setVerificationCode((current) => {
      const next = [...current];
      digits.forEach((digit, offset) => {
        const target = startIndex + offset;
        if (target < OTP_LENGTH) next[target] = digit;
      });
      return next;
    });
  }

  function handleOtpChange(index, value) {
    const digits = value.replace(/\D/g, "");
    if (!digits) {
      setVerificationCode((current) => {
        const next = [...current];
        next[index] = "";
        return next;
      });
      return;
    }

    const digitArray = digits.split("").slice(0, OTP_LENGTH - index);
    applyOtpDigits(index, digitArray);
    focusOtpIndex(Math.min(index + digitArray.length, OTP_LENGTH - 1));
  }

  function handleOtpKeyDown(index, event) {
    if (event.key === "Backspace") {
      if (verificationCode[index]) {
        setVerificationCode((current) => {
          const next = [...current];
          next[index] = "";
          return next;
        });
        return;
      }
      if (index > 0) {
        focusOtpIndex(index - 1);
      }
    }
  }

  function handleOtpPaste(event) {
    const digits = (event.clipboardData?.getData("text") || "")
      .replace(/\D/g, "")
      .slice(0, OTP_LENGTH);
    if (!digits) return;
    event.preventDefault();
    setVerificationCode(Array(OTP_LENGTH).fill(""));
    applyOtpDigits(0, digits.split(""));
    focusOtpIndex(Math.min(digits.length, OTP_LENGTH - 1));
  }

  async function sendSignupVerification({ resend = false } = {}) {
    setLoading(!resend);
    setResendLoading(resend);
    setFeedback("");

    try {
      const allAnswered = WORK_STYLE_QUESTIONS.every(
        (question) => responses[question.id]
      );
      const payload = {
        name: name.trim(),
        email: email.trim(),
        password,
      };
      if (allAnswered) {
        payload.work_style_responses = responses;
      }

      const data = await apiClient("/auth/signup/start", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      setVerificationId(data?.verification_id || "");
      setVerificationCode(Array(OTP_LENGTH).fill(""));
      setShowVerificationModal(true);
      setResendCooldownSec(Math.max(0, Number(data?.resend_cooldown_seconds || 0)));
      setFeedback(data?.message || "Verification code sent to your email.");
      window.setTimeout(() => focusOtpIndex(0), 120);
    } catch (error) {
      const waitSeconds = extractCooldownSeconds(error?.message);
      if (waitSeconds > 0) setResendCooldownSec(waitSeconds);
      setFeedback(error?.message || "Failed to send verification code.", true);
    } finally {
      setLoading(false);
      setResendLoading(false);
    }
  }

  async function handleCompleteSignup() {
    if (!currentPageComplete) {
      setFeedback("Answer all questions on this page before completing signup.", true);
      return;
    }

    const allAnswered = WORK_STYLE_QUESTIONS.every(
      (question) => responses[question.id]
    );
    if (!allAnswered) {
      setFeedback("Complete the full assessment before signup.", true);
      return;
    }

    if (accountCreated) {
      if (assessmentSaved) {
        setStep(3);
        setFeedback("");
        return;
      }
      setLoading(true);
      setFeedback("");
      try {
        await apiClient("/auth/work-style-assessment", {
          method: "POST",
          body: JSON.stringify({ work_style_responses: responses }),
        });
        setAssessmentSaved(true);
        setStep(3);
        setFeedback("Work-style profile saved. Continue with your skill profile.");
      } catch (error) {
        setFeedback(error?.message || "Failed to save work-style profile.", true);
      } finally {
        setLoading(false);
      }
      return;
    }

    setFeedback("Verify your email before continuing.", true);
  }

  async function handleVerifyCode() {
    const code = verificationCode.join("").trim();
    if (code.length !== OTP_LENGTH) {
      setFeedback("Enter the full 6-digit verification code.", true);
      return;
    }
    if (!verificationId) {
      setFeedback("Verification session missing. Request a new code.", true);
      return;
    }

    setVerificationLoading(true);
    setFeedback("");
    try {
      const data = await apiClient("/auth/signup/verify", {
        method: "POST",
        body: JSON.stringify({
          verification_id: verificationId,
          code,
        }),
      });

      if (typeof window !== "undefined" && data?.token) {
        safeLocalStorageSet("token", data.token);
        persistUserSession({
          id: data.id,
          name: data.name,
          email: data.email,
          role: data.role,
        });
      }

      const profile = await syncCurrentUserProfile({
        id: data?.id,
        name: data?.name,
        email: data?.email,
        role: data?.role,
      });

      setAccountCreated(true);
      setShowVerificationModal(false);
      setVerificationCode(Array(OTP_LENGTH).fill(""));
      if (isProjectManager(profile || data)) {
        setStep(4);
        setFeedback("Email verified. Opening Constella...");
        window.setTimeout(() => router.push("/dashboard"), 650);
        return;
      }
      setStep(2);
      setFeedback("Email verified. Continue with your work-style assessment.");
    } catch (error) {
      setFeedback(error?.message || "Verification failed.", true);
    } finally {
      setVerificationLoading(false);
    }
  }

  function getCategorySkills(category) {
    return skillsByCategory[category] || [];
  }

  function resetCurrentSkillProfile() {
    skillProfileVersionRef.current += 1;
    setExtractedGroups(createEmptySkillGroups());
    setManualGroups(createEmptySkillGroups());
    setSkillInputs(createEmptySkillInputs());
    setSkillsSaved(false);
  }

  function clearCurrentCvUpload() {
    cvExtractAbortRef.current?.abort();
    cvExtractAbortRef.current = null;
    cvExtractRequestIdRef.current += 1;
    setCvFile(null);
    setCvLoading(false);
    setSaveLoading(false);
    setFeedback("");
    resetCurrentSkillProfile();
  }

  function addManualSkill(category) {
    const value = (skillInputs[category] || "").trim();
    if (!value) return;
    skillProfileVersionRef.current += 1;
    setSkillsSaved(false);
    setManualGroups((current) => ({
      ...current,
      [category]: uniqueSkillsByName([...(current[category] || []), value]),
    }));
    setSkillInputs((current) => ({ ...current, [category]: "" }));
  }

  function removeSkill(skill) {
    const name = skillName(skill);
    if (!name) return;
    skillProfileVersionRef.current += 1;
    setSkillsSaved(false);
    setExtractedGroups((current) =>
      SKILL_CATEGORY_KEYS.reduce((groups, key) => {
        groups[key] = (current[key] || []).filter((item) => skillName(item) !== name);
        return groups;
      }, {})
    );
    setManualGroups((current) =>
      SKILL_CATEGORY_KEYS.reduce((groups, key) => {
        groups[key] = (current[key] || []).filter((item) => skillName(item) !== name);
        return groups;
      }, {})
    );
  }

  async function extractCvSkills(file) {
    if (!file) return;

    cvExtractAbortRef.current?.abort();
    const requestId = cvExtractRequestIdRef.current + 1;
    cvExtractRequestIdRef.current = requestId;
    const controller = new AbortController();
    cvExtractAbortRef.current = controller;

    setCvFile(file);
    setCvLoading(false);
    setSaveLoading(false);
    setFeedback("");
    resetCurrentSkillProfile();

    if (!/\.(pdf|docx?|txt)$/i.test(file.name)) {
      cvExtractAbortRef.current = null;
      setFeedback("Upload a PDF, DOC, DOCX, or TXT file.", true);
      return;
    }

    setCvLoading(true);

    try {
      const formData = new FormData();
      formData.append("file", file);
      const data = await apiClient("/cv/extract", {
        method: "POST",
        body: formData,
        signal: controller.signal,
      });
      if (
        !isMountedRef.current ||
        cvExtractRequestIdRef.current !== requestId ||
        controller.signal.aborted
      ) {
        return;
      }
      const summary = data?.summary || {};
      let nextGroups = buildSkillGroupsFromSummary(summary);
      const extractedCount = SKILL_CATEGORY_KEYS.reduce(
        (total, key) => total + (nextGroups[key]?.length || 0),
        0
      );
      if (!extractedCount && Array.isArray(data?.skills) && data.skills.length) {
        nextGroups = buildFallbackSkillGroups(data.skills);
      }
      if (process.env.NODE_ENV !== "production") {
        console.info("[cv/extract]", {
          filename: file.name,
          skills: data?.skills?.length || 0,
          summaryCounts: SKILL_CATEGORY_KEYS.reduce((counts, key) => {
            counts[key] = nextGroups[key]?.length || 0;
            return counts;
          }, {}),
          timing: data?.timing,
          fallback: data?.fallback,
        });
      }
      skillProfileVersionRef.current += 1;
      setExtractedGroups(nextGroups);
      setFeedback("Skills extracted. Review and save them before entering Constella.");
    } catch (error) {
      if (
        !isMountedRef.current ||
        cvExtractRequestIdRef.current !== requestId ||
        controller.signal.aborted
      ) {
        return;
      }
      setFeedback(error?.message || "Failed to extract skills from your CV.", true);
    } finally {
      if (
        isMountedRef.current &&
        cvExtractRequestIdRef.current === requestId
      ) {
        setCvLoading(false);
        if (cvExtractAbortRef.current === controller) {
          cvExtractAbortRef.current = null;
        }
      }
    }
  }

  function handleCvUpload(event) {
    const file = event.target.files?.[0];
    extractCvSkills(file);
  }

  function handleDrop(event) {
    event.preventDefault();
    setDragActive(false);
    extractCvSkills(event.dataTransfer.files?.[0]);
  }

  async function saveSkills({ quiet = false } = {}) {
    if (!currentSkillCount) {
      setFeedback("Extract or add at least one skill before continuing.", true);
      return false;
    }

    setSaveLoading(true);
    if (!quiet) setFeedback("");
    const saveRequestId = saveSkillsRequestIdRef.current + 1;
    saveSkillsRequestIdRef.current = saveRequestId;
    const profileVersion = skillProfileVersionRef.current;

    try {
      const data = await apiClient("/cv/save-skills", {
        method: "POST",
        body: JSON.stringify({
          skills: currentSkillNames,
          skills_by_category: skillsByCategory,
        }),
      });
      if (
        !isMountedRef.current ||
        saveSkillsRequestIdRef.current !== saveRequestId ||
        skillProfileVersionRef.current !== profileVersion
      ) {
        return false;
      }
      setSkillsSaved(true);
      if (!quiet) setFeedback(`Saved ${data?.saved_skills ?? 0} new skills.`);
      return true;
    } catch (error) {
      if (
        !isMountedRef.current ||
        saveSkillsRequestIdRef.current !== saveRequestId ||
        skillProfileVersionRef.current !== profileVersion
      ) {
        return false;
      }
      setFeedback(error?.message || "Failed to save skills.", true);
      return false;
    } finally {
      if (
        isMountedRef.current &&
        saveSkillsRequestIdRef.current === saveRequestId &&
        skillProfileVersionRef.current === profileVersion
      ) {
        setSaveLoading(false);
      }
    }
  }

  async function finishSkillsStep() {
    const saved = skillsSaved || (await saveSkills({ quiet: true }));
    if (!saved) return;

    setStep(4);
    setLoading(true);
    setFeedback("");
    window.setTimeout(() => {
      setLoading(false);
      router.push("/dashboard");
    }, 800);
  }

  return (
    <form
      className={`signup-form-shell work-style-signup ${className}`.trim()}
      onSubmit={handleStartAssessment}
    >
      {step === 1 ? (
        <section className="ws-signup-panel ws-panel-enter">
          <div className="inline-stepper" aria-hidden>
            {[1, 2, 3, 4].map((item) => (
              <span
                key={item}
                className={`inline-step ${step === item ? "active" : ""}`}
              />
            ))}
          </div>

          <div className="ws-form-grid">
            <div className="field">
              <label htmlFor="signup-name">Name</label>
              <input
                id="signup-name"
                className="input modern"
                type="text"
                placeholder="Bayan Ali"
                value={name}
                onChange={(event) => setName(event.target.value)}
                autoComplete="name"
                required
              />
            </div>

            <div className="field">
              <label htmlFor="signup-email">Email</label>
              <input
                id="signup-email"
                className="input modern"
                type="email"
                placeholder="you@example.com"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                autoComplete="email"
                required
              />
            </div>

            <div className="field">
              <label htmlFor="signup-password">Password</label>
              <div className="input modern password-wrap">
                <input
                  id="signup-password"
                  type={showPassword ? "text" : "password"}
                  placeholder="Create a secure password"
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  autoComplete="new-password"
                  required
                />
                <button
                  type="button"
                  className="ghost-icon"
                  onClick={() => setShowPassword((value) => !value)}
                  aria-label={showPassword ? "Hide password" : "Show password"}
                >
                  {showPassword ? <EyeOff size={17} /> : <Eye size={17} />}
                </button>
              </div>
            </div>

            <div className="field">
              <label htmlFor="signup-confirm-password">Confirm Password</label>
              <input
                id="signup-confirm-password"
                className="input modern"
                type={showPassword ? "text" : "password"}
                placeholder="Repeat your password"
                value={confirmPassword}
                onChange={(event) => setConfirmPassword(event.target.value)}
                autoComplete="new-password"
                required
              />
            </div>
          </div>

          <button className="btn-primary ws-wide-action" type="submit">
            {loading ? "Sending code..." : "Send verification code"}
          </button>
        </section>
      ) : null}

      {step === 2 ? (
        <section className="ws-assessment-panel ws-panel-enter">
          <div className="ws-assessment-top">
            <div>
              <span className="ws-kicker">Work-Style Assessment</span>
              <h2>Answer quickly. Go with the project&apos;s natural demand.</h2>
            </div>
            <strong>{assessmentProgress}%</strong>
          </div>

          <div className="ws-assessment-progress" aria-label="Assessment progress">
            <span style={{ width: `${assessmentProgress}%` }} />
          </div>

          <div className="ws-question-page" key={questionPage}>
            <div className="ws-page-meta">
              Page {questionPage + 1} of {questionPages.length}
            </div>

            {currentQuestions.map((question, index) => (
              <article className="ws-question-card" key={question.id}>
                <div className="ws-question-head">
                  <span>{question.id.toUpperCase()}</span>
                  <p>{question.dimension.replaceAll("_", " ")}</p>
                </div>
                <h3>{question.text}</h3>
                <div className="ws-likert-grid">
                  {LIKERT_OPTIONS.map((option) => {
                    const selected = responses[question.id] === option.value;
                    return (
                      <button
                        key={`${question.id}-${option.value}`}
                        type="button"
                        className={`ws-likert-card${selected ? " is-selected" : ""}`}
                        onClick={() => handleAnswer(question.id, option.value)}
                        aria-pressed={selected}
                      >
                        <strong>{option.value}</strong>
                        <span>{option.label}</span>
                      </button>
                    );
                  })}
                </div>
                {index === currentQuestions.length - 1 && !isLastQuestionPage ? (
                  <p className="ws-auto-note">
                    This page advances automatically after the last answer.
                  </p>
                ) : null}
              </article>
            ))}
          </div>

          <div className="actions ws-assessment-actions">
            <button
              type="button"
              className="ghost-btn"
              onClick={() => {
                if (questionPage === 0) {
                  setStep(1);
                } else {
                  goToPreviousQuestionPage();
                }
              }}
            >
              Back
            </button>
            {isLastQuestionPage ? (
              <button
                type="button"
                className="btn-primary"
                onClick={handleCompleteSignup}
                disabled={!currentPageComplete || loading}
              >
                Continue to skill extractor
              </button>
            ) : (
              <button
                type="button"
                className="btn-primary"
                onClick={goToNextQuestionPage}
                disabled={!currentPageComplete}
              >
                Next
              </button>
            )}
          </div>
        </section>
      ) : null}

      {step === 3 ? (
        <section className="ws-skills-panel ws-panel-enter">
          <div className="ws-assessment-top">
            <div>
              <span className="ws-kicker">Skill Extractor</span>
              <h2>Upload your CV so Constella can personalize staffing and learning.</h2>
            </div>
            <strong>{currentSkillCount}</strong>
          </div>

          <div
            className={`upload-card ${dragActive ? "dragging" : ""}`}
            onDrop={handleDrop}
            onDragOver={(event) => {
              event.preventDefault();
              setDragActive(true);
            }}
            onDragLeave={(event) => {
              event.preventDefault();
              setDragActive(false);
            }}
          >
            <div className="upload-info">
              <div className="upload-title-row">
                <span className="upload-icon" aria-hidden="true">
                  {cvFile ? <CheckCircle2 size={20} /> : <UploadCloud size={20} />}
                </span>
                <div>
                  <p className="upload-title">Upload your CV</p>
                  <p className="upload-sub">
                    PDF, DOCX, or TXT. Skills are extracted automatically.
                  </p>
                </div>
              </div>
              <label className="upload-btn">
                <input
                  type="file"
                  accept=".pdf,.doc,.docx,.txt"
                  onChange={handleCvUpload}
                  hidden
                />
                <FileText size={16} aria-hidden="true" />
                Browse file
              </label>
              {cvFile ? (
                <div className="upload-file">
                  <span>
                    {cvFile.name} ({Math.round(cvFile.size / 1024)} KB)
                  </span>
                  <button
                    type="button"
                    className="upload-remove"
                    onClick={clearCurrentCvUpload}
                    aria-label="Remove file"
                  >
                    x
                  </button>
                </div>
              ) : (
                <p className="upload-file hint">
                  Drag and drop your file here, or browse from your device.
                </p>
              )}
            </div>
          </div>

          <section className="signup-skills-panel">
            <div className="signup-skills-head">
              <div>
                <span>Review skills</span>
                <h3>Confirm what we found</h3>
              </div>
              <div className={`signup-save-state${skillsSaved ? " is-saved" : ""}`}>
                {skillsSaved ? "Saved" : `${currentSkillCount} skills`}
              </div>
            </div>

            {cvLoading ? (
              <div className="signup-extracting" role="status">
                <span className="signup-extracting-dot" />
                Extracting skills from your CV...
              </div>
            ) : null}

            <div className="signup-skill-grid">
              {SKILL_CATEGORIES.map((category) => {
                const categorySkills = getCategorySkills(category.key);
                return (
                  <div className="signup-skill-card" key={category.key}>
                    <div className="signup-skill-card-head">
                      <h4>{category.title}</h4>
                      <span>{categorySkills.length}</span>
                    </div>

                    {categorySkills.length ? (
                      <div className="chips">
                        {categorySkills.map((skill) => {
                          const nameValue = skillName(skill);
                          return (
                            <span
                              key={`${category.key}-${nameValue.toLowerCase()}`}
                              className="chip chip-animate"
                            >
                              {nameValue}
                              <button
                                type="button"
                                className="chip-remove"
                                aria-label={`Remove ${nameValue}`}
                                onClick={() => removeSkill(skill)}
                              >
                                -
                              </button>
                            </span>
                          );
                        })}
                      </div>
                    ) : (
                      <p className="field-hint skills-placeholder">{category.empty}</p>
                    )}

                    <div className="add-skill-inline add-skill-inline--compact">
                      <input
                        className="input modern input-compact"
                        placeholder={category.placeholder}
                        value={skillInputs[category.key]}
                        onChange={(event) =>
                          setSkillInputs((current) => ({
                            ...current,
                            [category.key]: event.target.value,
                          }))
                        }
                        onKeyDown={(event) => {
                          if (event.key === "Enter") {
                            event.preventDefault();
                            addManualSkill(category.key);
                          }
                        }}
                      />
                      <button
                        type="button"
                        className="pill-add icon-only pill-add--compact"
                        onClick={() => addManualSkill(category.key)}
                        aria-label={`Add ${category.title.toLowerCase()}`}
                      >
                        +
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>

            <button
              type="button"
              className="signup-save-secondary"
              onClick={() => saveSkills()}
              disabled={cvLoading || saveLoading || currentSkillCount === 0}
            >
              {saveLoading ? "Saving..." : skillsSaved ? "Skills saved" : "Save skills"}
            </button>
          </section>

          <div className="actions ws-assessment-actions">
            <button type="button" className="ghost-btn" onClick={() => setStep(2)}>
              Back
            </button>
            <button
              type="button"
              className="btn-primary"
              onClick={finishSkillsStep}
              disabled={cvLoading || saveLoading || currentSkillCount === 0}
            >
              Open Constella
            </button>
          </div>
        </section>
      ) : null}

      {step === 4 ? (
        <section className="ws-complete-panel ws-panel-enter" role="status">
          <div className="ws-orbit" aria-hidden>
            <Sparkles size={28} />
          </div>
          <h2>Opening Constella...</h2>
          <p>
            Your work profile and skill profile are ready. We are preparing your
            dashboard.
          </p>
          <div className="ws-loading-bar">
            <span />
          </div>
          {!loading ? (
            <div className="ws-success-mark">
              <CheckCircle2 size={18} />
              Profile generated
            </div>
          ) : null}
        </section>
      ) : null}

      {message ? (
        <div className={`${isError ? "error" : "success"} form-message`} role="alert">
          {message}
        </div>
      ) : null}

      {showVerificationModal ? (
        <div
          className="signup-verify-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="verify-title"
        >
          <div className="signup-verify-modal">
            <h3 id="verify-title">Verify your email</h3>
            <p>
              Enter the 6-digit code sent to <strong>{email}</strong>.
            </p>
            <div className="signup-verify-otp" onPaste={handleOtpPaste}>
              {verificationCode.map((digit, index) => (
                <input
                  key={`otp-${index}`}
                  ref={(element) => {
                    otpInputsRef.current[index] = element;
                  }}
                  type="text"
                  inputMode="numeric"
                  autoComplete={index === 0 ? "one-time-code" : "off"}
                  className="signup-verify-otp-input"
                  maxLength={1}
                  value={digit}
                  onChange={(event) => handleOtpChange(index, event.target.value)}
                  onKeyDown={(event) => handleOtpKeyDown(index, event)}
                  aria-label={`Verification code digit ${index + 1}`}
                />
              ))}
            </div>
            <div className="signup-verify-actions">
              <button
                type="button"
                className="ghost-btn"
                onClick={() => sendSignupVerification({ resend: true })}
                disabled={resendLoading || verificationLoading || resendCooldownSec > 0}
              >
                {resendLoading
                  ? "Resending..."
                  : resendCooldownSec > 0
                    ? `Resend in ${resendCooldownSec}s`
                    : "Resend code"}
              </button>
              <button
                type="button"
                className="btn-primary"
                onClick={handleVerifyCode}
                disabled={verificationLoading}
              >
                {verificationLoading ? "Verifying..." : "Verify code"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </form>
  );
}
