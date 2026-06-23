"use client";

import { useEffect, useState } from "react";
import PageWrapper from "../../components/PageWrapper";
import SignupForm from "../../components/SignupForm";
import Link from "next/link";
import Logo from "../../components/Logo";

export default function SignupPage() {
  const [step, setStep] = useState(1);
  const progressValue = Math.round((step / 4) * 100);
  const isStepOne = step === 1;

  useEffect(() => {
    const root = document.documentElement;
    const body = document.body;
    root.classList.add("no-page-scroll");
    body.classList.add("no-page-scroll");
    return () => {
      root.classList.remove("no-page-scroll");
      body.classList.remove("no-page-scroll");
    };
  }, []);

  return (
    <PageWrapper className="signup-bg">
      <div className="auth-page-back">
        <Link href="/" className="back-button" aria-label="Go back">
          <span className="arrow" aria-hidden>
            ←
          </span>
        </Link>
      </div>
      <div
        className={`signup-container ${
          step >= 2 ? "signup-step-two" : "signup-step-one"
        }`}
      >
        {/* Left progress */}
        <aside className="progress-card progress-hero">
          <div className="progress-accent" aria-hidden />
          <div className="progress-accent soft" aria-hidden />
          <div className="progress-veil" aria-hidden />

          <Logo className="progress-logo-img" showName />

          <div className="progress-head center">
            {/* <p className="progress-kicker">Onboarding</p> */}
            <h2>Get Started with Constella</h2>
            <p className="progress-sub">
              Create your account, work-style profile, and skill profile.
            </p>
          </div>

          <div className="progress-steps stacked">
            <div className={`progress-step pill ${step === 1 ? "active" : ""}`}>
              <span className="bullet number">1</span>
              <div className="label">
                <p className="label-title">Sign up your account</p>
              </div>
              {step === 1 && <span className="pulse" aria-hidden />}
            </div>
            <div className={`progress-step pill ${step === 2 ? "active" : ""}`}>
              <span className="bullet number">2</span>
              <div className="label">
                <p className="label-title">Work-style assessment</p>
              </div>
              {step === 2 && <span className="pulse" aria-hidden />}
            </div>
            <div className={`progress-step pill ${step === 3 ? "active" : ""}`}>
              <span className="bullet number">3</span>
              <div className="label">
                <p className="label-title">Extract skills</p>
              </div>
              {step === 3 && <span className="pulse" aria-hidden />}
            </div>
            <div className={`progress-step pill ${step === 4 ? "active" : ""}`}>
              <span className="bullet number">4</span>
              <div className="label">
                <p className="label-title">Open Constella</p>
              </div>
              {step === 4 && <span className="pulse" aria-hidden />}
            </div>
          </div>

          <div
            className="progress-bar"
            role="progressbar"
            aria-valuenow={progressValue}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-label="Signup progress"
          >
            <span
              className="progress-bar-fill"
              style={{ width: `${progressValue}%` }}
            />
          </div>
        </aside>

        {/* Right form */}
        <section className="form-card auth-form-card">
          <div className="auth-form-scroll">
            <div className="form-head">
              <p className="progress-kicker small">Step {step} of 4</p>
              <h1>
                {isStepOne
                  ? "Sign Up Account"
                  : step === 2
                    ? "Work-Style Assessment"
                    : step === 3
                      ? "Extract Your Skills"
                      : "Opening Constella"}
              </h1>
              <p>
                {isStepOne
                  ? "Enter your personal data and verify your email."
                  : step === 2
                    ? "Answer a short work-style assessment to personalize your profile."
                    : step === 3
                      ? "Upload your CV so we can personalize staffing, learning, and recommendations."
                      : "We are preparing your personalized workspace."}
              </p>
            </div>

            <SignupForm step={step} setStep={setStep} />

            {isStepOne && (
              <div className="form-footer">
                <span>Already have an account?</span>{" "}
                <Link href="/login" className="footer-link">
                  Log in
                </Link>
              </div>
            )}
          </div>
        </section>
      </div>
    </PageWrapper>
  );
}
