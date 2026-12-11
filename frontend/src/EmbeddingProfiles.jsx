import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api.js";
import { dateValue } from "./analysisView.js";
import DataTable from "./DataTable.jsx";
import Dialog from "./Dialog.jsx";
import MoreActions from "./MoreActions.jsx";
import NavigationAction from "./NavigationAction.jsx";
import { embeddingBaseURL, embeddingDraft, embeddingProfileError, embeddingProfilePayload, embeddingProfileProblem, embeddingTargetChanged, safeEmbeddingIssue } from "./embeddingProfiles.js";
import { allowedInternalTarget, internalTargetAddress } from "./internalEgress.js";
import { useR5Words } from "./R5Evaluation.jsx";
import "./embeddingProfiles.css";

const initialRead = { profiles: null, targets: null, loading: true, profileError: null, targetError: null };

function ProfileProblem({ issue, operation, compact = false }) {
  const w = useR5Words();
  if (!issue) return null;
  const { message, reference } = embeddingProfileProblem(issue, w, operation);
  const prefixes = {
    profiles: w("임베딩 프로필 조회", "Load embedding profiles"),
    targets: w("내부 연결 대상 조회", "Load internal targets"),
    verify: w("연결 검증", "Connection validation"),
  };
  const Tag = compact ? "small" : "p";
  return <Tag className={compact ? "embedding-profile-problem" : "error embedding-profile-problem"} role={compact ? undefined : "alert"}>
    {!compact && prefixes[operation] && <strong>{prefixes[operation]}</strong>}
    <span>{message}</span>{reference && <code dir="ltr">{reference}</code>}
  </Tag>;
}

function Verification({ profile, targetAvailable, alertShown }) {
  const w = useR5Words();
  const verified = profile.verification_status === "verified" && targetAvailable;
  const failed = profile.verification_status === "failed";
  const at = dateValue(profile.last_verified_at);
  return <>
    <span className={`status ${verified ? "status-verified" : failed ? "status-failed" : "status-draft"}`}>
      {verified ? w("검증 완료", "Validated") : failed ? w("검증 실패", "Validation failed") : w("미검증", "Unvalidated")}
    </span>
    {at && targetAvailable && <small><time dateTime={at.toISOString()}>{at.toLocaleString(w("ko-KR", "en-US"))}</time></small>}
    {!alertShown && (failed || (profile.is_active && !verified && profile.verification_error)) &&
      <ProfileProblem issue={safeEmbeddingIssue(profile.verification_error)} operation="verify" compact />}
  </>;
}

function EmbeddingEditor({ editor, targets, busy, changed, canSave, setDraft, onSave, onCancel }) {
  const w = useR5Words(), heading = useRef(null);
  const { profile, draft } = editor;
  const endpoint = embeddingBaseURL(draft, targets);
  const moved = embeddingTargetChanged(endpoint, profile?.base_url);
  const needsValidation = profile && (moved || draft.modelName.trim() !== profile.model_name || draft.clearKey || Boolean(draft.apiKey));
  const update = key => event => setDraft({ ...draft, [key]: event.target.value });
  useEffect(() => { heading.current?.focus({ preventScroll: true }); }, []);

  return <form className="panel form-panel embedding-profile-editor" onSubmit={onSave}>
    <div className="panel-head"><div><h2 ref={heading} tabIndex={-1}>{profile ? w("임베딩 모델 편집", "Edit embedding model") : w("임베딩 모델 추가", "Add embedding model")}</h2><p className="ux-muted">{w("모델을 저장한 뒤 연결을 검증하고 테스트에 사용할 수 있습니다.", "Save the model, then validate it before use in Test.")}</p></div></div>
    {changed && <p className="error" role="alert">{w("이 프로필이 변경되었습니다. 목록으로 돌아가 최신 프로필을 다시 여세요.", "This profile changed. Return to the list and reopen the latest profile.")}</p>}
    <fieldset disabled={Boolean(busy) || changed}>
      <div className="form-grid">
        <label>{w("프로필 이름", "Profile name")}<input required maxLength={120} value={draft.name} onChange={update("name")} autoComplete="off" placeholder={w("예: 근거 유사도 모델", "e.g. Evidence similarity")} /></label>
        <label>{w("모델 ID", "Model ID")}<input required maxLength={255} value={draft.modelName} onChange={update("modelName")} autoComplete="off" spellCheck={false} /></label>
        <label>{w("내부 연결 대상", "Internal target")}<select aria-label={w("내부 연결 대상", "Internal target")} value={draft.targetId} onChange={update("targetId")} required disabled={!targets?.length}>
          <option value="">{w("등록된 IP와 포트 선택", "Select an approved IP and port")}</option>
          {(targets || []).map(item => <option key={item.id} value={item.id}>{internalTargetAddress(item)}{item.description ? ` (${item.description})` : ""}</option>)}
        </select></label>
        <label>{w("연결 방식", "Connection protocol")}<select aria-label={w("연결 방식", "Connection protocol")} value={draft.protocol} onChange={update("protocol")}><option value="http">HTTP</option><option value="https">HTTPS</option></select></label>
        <label>API Key {w("(선택)", "(optional)")}<input type="password" value={draft.apiKey} onChange={update("apiKey")} maxLength={4096} autoComplete="new-password" spellCheck={false} disabled={draft.clearKey}
          placeholder={profile?.has_api_key && !moved ? w("비워두면 저장된 키 사용", "Leave blank to use the stored key") : w("인증이 필요한 경우 입력", "Enter if authentication is required")} /></label>
        <label>{w("중복 후보 기준 (선택)", "Duplicate candidate threshold (optional)")}<input type="number" min="-1" max="1" step="any" value={draft.threshold} onChange={update("threshold")} placeholder={w("비워두면 점수만 표시", "Leave blank to show scores only")} /></label>
      </div>
      {profile?.has_api_key && <label className="checkbox-row"><input type="checkbox" checked={draft.clearKey} onChange={event => setDraft({ ...draft, clearKey: event.target.checked, apiKey: "" })} />{w("저장된 API Key 삭제", "Remove stored API key")}</label>}
      {endpoint && <p className="embedding-profile-address"><strong>{w("연결 주소", "Endpoint")}</strong> <code>{endpoint}</code></p>}
      {moved && profile?.has_api_key && !draft.clearKey && !draft.apiKey && <p className="notice">{embeddingProfileError("replace_key", w)}</p>}
      {needsValidation && <p className="ux-muted">{w("이 연결을 저장한 뒤 다시 검증하고 테스트에 지정하세요.", "Save, validate the new connection, then select it for Test.")}</p>}
    </fieldset>
    <div className="action-row"><button type="submit" className="primary" disabled={!canSave || !targets?.length || changed}>{busy ? w("저장 중…", "Saving…") : w("저장", "Save")}</button><button type="button" className="secondary" disabled={Boolean(busy)} onClick={onCancel}>{w("목록으로", "Back to list")}</button></div>
  </form>;
}

export default function EmbeddingProfiles() {
  const w = useR5Words();
  const [read, setRead] = useState(initialRead);
  const [editor, setEditor] = useState(null), [deleting, setDeleting] = useState(null);
  const [busy, setBusy] = useState(null), [issue, setIssue] = useState(null), [notice, setNotice] = useState("");
  const readRequest = useRef(null), actionRequest = useRef(null), listHeading = useRef(null), wasEditing = useRef(false);

  const reload = useCallback(async () => {
    readRequest.current?.abort();
    const controller = new AbortController(), options = { signal: controller.signal };
    readRequest.current = controller;
    setRead(previous => ({ ...previous, loading: true, profileError: null, targetError: null }));
    const [profiles, targets] = await Promise.allSettled([api.embeddingProfiles(options), api.internalEgress(options)]);
    if (controller.signal.aborted) return;
    const items = profiles.status === "fulfilled" && Array.isArray(profiles.value?.items) ? profiles.value.items : null;
    const allowed = targets.status === "fulfilled" && Array.isArray(targets.value) ? targets.value : null;
    setRead(previous => ({ profiles: items ?? previous.profiles, targets: allowed, loading: false,
      profileError: items === null ? safeEmbeddingIssue(profiles.status === "rejected" ? profiles.reason : "embedding_profile_response_invalid") : null,
      targetError: allowed === null ? safeEmbeddingIssue(targets.status === "rejected" ? targets.reason : null) : null }));
  }, []);

  useEffect(() => {
    void reload();
    return () => { readRequest.current?.abort(); actionRequest.current?.abort(); };
  }, [reload]);

  const blocked = Boolean(busy || read.loading || read.profileError);
  const editorProfile = editor?.profile;
  const editChanged = editorProfile && read.profiles?.find(profile => profile.id === editorProfile.id)?.revision !== editorProfile.revision;
  const dismissEditor = () => { setEditor(null); setIssue(null); };
  const editing = Boolean(editor);
  useEffect(() => {
    if (wasEditing.current && !editing) listHeading.current?.focus({ preventScroll: true });
    wasEditing.current = editing;
  }, [editing]);

  function edit(profile = null) {
    setIssue(null); setNotice(""); setEditor({ profile, draft: embeddingDraft(profile, read.targets) });
  }

  async function run(kind, profile, action, onSuccess) {
    if (actionRequest.current || blocked) return;
    const controller = new AbortController();
    actionRequest.current = controller;
    setBusy({ kind, id: profile?.id }); setIssue(null); setNotice("");
    try {
      const result = await action({ signal: controller.signal });
      if (!controller.signal.aborted) { onSuccess(result); await reload(); }
    } catch (error) {
      if (!controller.signal.aborted) {
        const problem = safeEmbeddingIssue(error);
        setIssue({ problem, operation: kind, profileId: profile?.id });
        if (["embedding_profile_changed", "embedding_profile_not_found", "embedding_target_not_allowed"].includes(problem.code)) await reload();
      }
    } finally {
      if (!controller.signal.aborted) { actionRequest.current = null; setBusy(null); }
    }
  }

  function save(event) {
    event.preventDefault();
    if (!editor || editChanged) return;
    const { payload, error } = embeddingProfilePayload(editor.draft, editorProfile, read.targets);
    if (error) { setIssue({ problem: safeEmbeddingIssue(error), operation: "save" }); return; }
    void run("save", editorProfile, options => editorProfile ? api.updateEmbeddingProfile(editorProfile.id, payload, options)
      : api.createEmbeddingProfile(payload, options), result => {
      dismissEditor(); setNotice(result?.verification_status === "verified" ? "saved" : "saved_unverified");
    });
  }

  function execute(kind, profile) {
    const request = { verify: api.verifyEmbeddingProfile, activate: api.activateEmbeddingProfile,
      deactivate: api.deactivateEmbeddingProfile, remove: api.removeEmbeddingProfile }[kind];
    void run(kind, profile, options => request(profile.id, profile.revision, options), result => {
      if (kind === "verify" && result?.verification_status !== "verified") {
        const recorded = result?.verification_status === "failed";
        setIssue({ problem: safeEmbeddingIssue(recorded ? result.verification_error : "embedding_profile_response_invalid"), operation: kind, profileId: profile.id, recorded });
        return;
      }
      if (kind === "remove") setDeleting(null);
      setNotice(kind);
    });
  }

  const messages = { saved: w("프로필을 저장했습니다.", "Profile saved."), saved_unverified: w("프로필을 저장했습니다. 연결을 검증하세요.", "Profile saved. Validate the connection next."),
    verify: w("검증을 완료했습니다. 이 모델을 테스트에 지정할 수 있습니다.", "Validation passed. This model can be used in Test."),
    activate: w("테스트의 근거 유사도 모델로 지정했습니다.", "Selected for Test evidence similarity."),
    deactivate: w("테스트용 지정을 해제했습니다.", "Removed from Test use."), remove: w("임베딩 프로필을 삭제했습니다.", "Embedding profile deleted.") };
  const changingSelection = busy?.kind === "activate" || busy?.kind === "deactivate";

  return <div className="page-stack settings-workspace embedding-profiles">
    <ProfileProblem issue={read.profileError} operation="profiles" />
    <ProfileProblem issue={read.targetError} operation="targets" />
    {!deleting && <ProfileProblem issue={issue?.problem} operation={issue?.operation} />}
    {notice && <p className="notice" role="status">{messages[notice]}</p>}
    {changingSelection && <p role="status" className="ux-muted">{busy.kind === "activate" ? w("테스트용으로 지정 중…", "Selecting for Test…") : w("테스트용 지정 해제 중…", "Removing from Test…")}</p>}
    {editor ? <EmbeddingEditor editor={editor} targets={read.targets} busy={busy} changed={editChanged} canSave={!blocked} setDraft={draft => setEditor({ ...editor, draft })} onSave={save} onCancel={dismissEditor} /> : <section className="panel profile-section">
      <div className="panel-head embedding-profile-header"><div><h2 ref={listHeading} tabIndex={-1}>{w("임베딩 모델 연결", "Embedding model connections")}</h2><p className="ux-muted">{w("테스트의 근거 유사도를 비교할 내부 vLLM 모델을 지정합니다. 검증에는 고정된 예시 문장만 보냅니다.", "Select an internal vLLM model for Test evidence similarity. Validation sends only fixed sample sentences.")}</p></div><div className="ux-toolbar">
        <button type="button" className="secondary" disabled={Boolean(busy) || read.loading} onClick={reload}>{w("새로고침", "Refresh")}</button>
        <button type="button" className="primary" disabled={blocked || !read.targets?.length} onClick={() => edit()}>{w("임베딩 모델 추가", "Add embedding model")}</button>
      </div></div>
      <DataTable label={w("임베딩 모델 목록", "Embedding model list")} data={read.profiles || []} columns={[
        { id: "name", header: w("프로필 / 모델", "Profile / model"), minWidth: 180, render: profile => <><strong>{profile.name}</strong><small>{profile.model_name}</small><small>{profile.base_url}</small></> },
        { id: "verification", header: w("연결 검증", "Connection validation"), minWidth: 145, render: profile => <Verification profile={profile} targetAvailable={Boolean(allowedInternalTarget(profile.base_url, read.targets))} alertShown={issue?.recorded && issue.profileId === profile.id} /> },
        { id: "usage", header: w("테스트 사용", "Test use"), minWidth: 140, render: profile => {
          const available = Boolean(allowedInternalTarget(profile.base_url, read.targets));
          return profile.is_active ? <span className={`status ${available && profile.verification_status === "verified" ? "status-production" : "status-inconclusive"}`}>
            {available && profile.verification_status === "verified" ? w("사용 중", "In use") : w("검증 필요", "Validation required")}</span> : <span className="ux-muted">{w("미지정", "Not selected")}</span>;
        } },
        { id: "actions", header: w("관리", "Manage"), minWidth: 240, render: profile => {
          const allowed = Boolean(allowedInternalTarget(profile.base_url, read.targets)), verifying = busy?.kind === "verify" && busy?.id === profile.id;
          return <div className="embedding-profile-actions">
            <button type="button" className="secondary small" disabled={blocked || !allowed} onClick={() => execute("verify", profile)}>{verifying ? w("검증 중…", "Validating…") : w("검증", "Validate")}</button>
            {!profile.is_active && <button type="button" className="secondary small" disabled={blocked || !allowed || profile.verification_status !== "verified"} onClick={() => execute("activate", profile)}>{w("테스트에 사용", "Use in Test")}</button>}
            <MoreActions label={`${profile.name} ${w("관리", "actions")}`}>
              <button type="button" disabled={blocked} onClick={() => edit(profile)}>{w("편집", "Edit")}</button>
              {profile.is_active && <button type="button" disabled={blocked} onClick={() => execute("deactivate", profile)}>{w("테스트 사용 해제", "Remove from Test")}</button>}
              <button type="button" disabled={blocked} onClick={() => { setIssue(null); setDeleting(profile); }}>{w("삭제", "Delete")}</button>
            </MoreActions>
          </div>;
        } },
      ]} empty={read.loading ? w("프로필을 불러오는 중…", "Loading profiles…") : read.profileError ? w("프로필을 조회할 수 없습니다.", "Profiles unavailable.") : w("등록된 임베딩 모델이 없습니다.", "No embedding models are registered.")} />
      <div className="embedding-profile-footer">{read.targets && !read.targets.length && <p className="ux-muted">{w("모델을 등록하기 전에 내부 IP와 포트를 허용 목록에 추가하세요.", "Add the internal IP and port to the allowlist before registering a model.")}</p>}<NavigationAction href="#connect/vllm-targets">{w("vLLM 연결 대상", "vLLM targets")}</NavigationAction></div>
    </section>}
    <Dialog open={Boolean(deleting)} title={w("임베딩 프로필 삭제", "Delete embedding profile")} onClose={() => { if (!busy) { setDeleting(null); setIssue(null); } }}>
      {deleting && <><p>{w(`${deleting.name} 프로필을 삭제합니다.`, `Delete the ${deleting.name} profile.`)}</p>
        {deleting.is_active && <p className="notice">{w("삭제하면 테스트용 지정이 해제됩니다. 기존 비교 기록은 열람할 수 있습니다.", "Deleting it clears the Test selection. Saved comparisons remain available.")}</p>}
        <ProfileProblem issue={issue?.problem} operation={issue?.operation} />
        <div className="action-row"><button type="button" className="secondary" disabled={Boolean(busy)} onClick={() => { setDeleting(null); setIssue(null); }}>{w("취소", "Cancel")}</button><button type="button" className="primary danger" disabled={blocked} onClick={() => execute("remove", deleting)}>{busy ? w("삭제 중…", "Deleting…") : w("프로필 삭제", "Delete profile")}</button></div>
      </>}
    </Dialog>
  </div>;
}
