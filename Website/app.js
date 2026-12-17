import { createClient } from "https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2.49.1/+esm";

const config = window.HIGH3_CONFIG || {};
const $ = (id) => document.getElementById(id);
const views = {
  offline: $("offline-view"),
  initializing: $("initializing-view"),
  auth: $("auth-view"),
  chat: $("chat-view"),
};
let supabase;
let session = null;
let currentUser = null;
let currentConversation = null;
let statusSnapshot = null;
let authMode = "signin";
let busy = false;
let workerWasActive = false;
let authExpanded = false;
let pollTimer;
let toastTimer;
const failedJobsShown = new Set();
const GiB = 1024 ** 3;

function showToast(message) {
  const toast = $("toast");
  toast.textContent = message;
  toast.classList.add("visible");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove("visible"), 4200);
}

function bytesToGB(bytes) {
  return `${(bytes / 1_000_000_000).toFixed(2)} GB`;
}

function isAnonymousUser() {
  return Boolean(currentUser?.is_anonymous);
}

function workerIsActive(status) {
  return Boolean(
    status &&
    status.state === "ready" &&
    status.inference_verified === true &&
    status.worker_expires_at &&
    Date.parse(status.worker_expires_at) > Date.now()
  );
}

function showOnly(name) {
  for (const [viewName, element] of Object.entries(views)) {
    element.hidden = viewName !== name;
  }
}

function showOfflineState(status, message) {
  $("offline-detail").textContent = message || status?.message || "";
  $("offline-auth-toggle").hidden = Boolean(session && currentUser);
  $("send-button").disabled = busy || !session || !currentConversation;
  if (session && currentUser) {
    document.body.classList.remove("auth-expanded");
    document.body.classList.add("queue-mode");
    $("worker-notice").textContent =
      "AI worker unavailable. Your message will be saved securely and processed in a future scheduled session; replies are not immediate.";
    showOnly("offline");
    views.chat.hidden = false;
    if (!currentConversation) void createConversation();
    return;
  }
  document.body.classList.remove("queue-mode");
  $("worker-notice").textContent = "";
  if (authExpanded) {
    document.body.classList.add("auth-expanded");
    showOnly("offline");
    views.auth.hidden = false;
    updateAuthPanel();
  } else {
    document.body.classList.remove("auth-expanded");
    showOnly("offline");
  }
}

function renderStatus(status) {
  statusSnapshot = status;
  const chip = $("status-chip");
  const state = status?.state || "offline";
  const active = workerIsActive(status);
  chip.dataset.state = state === "ready" && !active ? "offline" : state;
  if (active) {
    document.body.classList.remove("auth-expanded");
    document.body.classList.remove("queue-mode");
    $("offline-auth-toggle").hidden = true;
    $("status-label").textContent = "Worker active";
    $("worker-notice").textContent = "Worker session is active. Requests are processed by local Qwen3-14B inference.";
    $("send-button").disabled = busy || !session || !currentConversation;
    if (!workerWasActive && session && currentUser && currentConversation) void refreshConversationForWorker();
    workerWasActive = true;
    if (session && currentUser) {
      showOnly("chat");
      if (!currentConversation) void createConversation();
    } else {
      showOnly("auth");
    }
    return;
  }

  workerWasActive = false;
  if (state === "initializing") {
    if (!status.worker_expires_at || Date.parse(status.worker_expires_at) <= Date.now()) {
      chip.dataset.state = "offline";
      $("status-label").textContent = "Unavailable";
      showOfflineState(status, "Initialization status is stale; High3.0 readiness could not be verified.");
      return;
    }
    document.body.classList.remove("auth-expanded");
    document.body.classList.remove("queue-mode");
    $("offline-auth-toggle").hidden = true;
    $("status-label").textContent = "Preparing";
    $("stage-label").textContent = status.stage || "Preparing High3.0";
    const downloaded = Number(status.downloaded_bytes) || 0;
    const total = status.total_bytes !== null && status.total_bytes !== undefined &&
      Number.isFinite(Number(status.total_bytes)) ? Number(status.total_bytes) : null;
    const restored = status.cache_restored === true;
    $("download-heading").textContent = restored
      ? "Restoring High3.0 from model cache"
      : status.stage === "Downloading High3.0" ? "Downloading High3.0" : "High3.0 installation";
    $("download-size").textContent = total === null
      ? `${bytesToGB(downloaded)} downloaded / size unknown`
      : restored
        ? `${bytesToGB(downloaded)} downloaded / ${bytesToGB(total)} cached`
        : `${bytesToGB(downloaded)} / ${bytesToGB(total)}`;
    const percentage = restored ? 100 : total && total > 0 ? Math.min(100, downloaded * 100 / total) : null;
    $("download-percent").textContent = restored ? "Cached" : percentage === null ? "—" : `${percentage.toFixed(2)}%`;
    $("download-progress").style.width = percentage === null ? "0%" : `${percentage}%`;
    document.querySelector(".progress-track").setAttribute("aria-valuenow", percentage === null ? "0" : String(Math.round(percentage)));
    $("offline-detail").textContent = "";
    $("worker-notice").textContent = "";
    $("send-button").disabled = true;
    showOnly("initializing");
    return;
  }

  $("status-label").textContent = state === "error" ? "Unavailable" : "Offline";
  showOfflineState(
    status,
    state === "ready" ? "The worker heartbeat expired; readiness could not be verified." : status?.message
  );
}

function updateAuthPanel() {
  const signedIn = Boolean(session && currentUser);
  const anonymous = isAnonymousUser();
  $("auth-form").hidden = signedIn;
  document.querySelector(".auth-tabs").hidden = signedIn;
  $("auth-anonymous-button").hidden = signedIn;
  $("signed-in-panel").hidden = !signedIn;
  $("auth-clear-memory-button").hidden = anonymous;
  $("auth-delete-account-button").hidden = anonymous;
  $("delete-account-button").hidden = anonymous;
  if (signedIn) {
    $("signed-in-label").textContent = anonymous
      ? "Guest chat is ready"
      : `Signed in as ${currentUser.email || "your account"}`;
  }
}

async function refreshStatus() {
  if (!supabase) {
    renderStatus(null);
    return;
  }
  const { data, error } = await supabase
    .from("system_status")
    .select("state,stage,downloaded_bytes,total_bytes,cache_restored,inference_verified,worker_expires_at,message,updated_at")
    .eq("id", 1)
    .maybeSingle();
  if (error) {
    renderStatus(null);
    $("offline-detail").textContent = "Live system status could not be verified.";
    return;
  }
  renderStatus(data);
}

function selectAuthMode(mode) {
  authMode = mode;
  $("signin-tab").classList.toggle("active", mode === "signin");
  $("signup-tab").classList.toggle("active", mode === "signup");
  $("signin-tab").setAttribute("aria-selected", String(mode === "signin"));
  $("signup-tab").setAttribute("aria-selected", String(mode === "signup"));
  $("auth-submit").textContent = mode === "signin" ? "Sign in" : "Create account";
  $("password").autocomplete = mode === "signin" ? "current-password" : "new-password";
  $("auth-feedback").textContent = "";
}

async function submitAuth(event) {
  event.preventDefault();
  if (!supabase) return;
  const button = $("auth-submit");
  button.disabled = true;
  $("auth-feedback").textContent = "";
  const email = $("email").value.trim();
  const password = $("password").value;
  const result = authMode === "signin"
    ? await supabase.auth.signInWithPassword({ email, password })
    : await supabase.auth.signUp({ email, password });
  button.disabled = false;
  if (result.error) {
    $("auth-feedback").textContent = result.error.message;
    return;
  }
  if (authMode === "signup" && !result.data.session) {
    $("auth-feedback").textContent = "Check your email to confirm your account, then sign in.";
    return;
  }
  session = result.data.session;
  currentUser = result.data.user;
  $("password").value = "";
  updateAuthPanel();
  await loadAccount();
  await refreshStatus();
}

async function startAnonymousChat() {
  if (!supabase) {
    showToast("Guest chat needs the Supabase public configuration.");
    return;
  }
  if (session && currentUser) {
    await loadAccount();
    await refreshStatus();
    return;
  }
  for (const id of ["continue-anonymous", "auth-anonymous-button"]) {
    $(id).disabled = true;
  }
  $("auth-feedback").textContent = "";
  const { data, error } = await supabase.auth.signInAnonymously();
  for (const id of ["continue-anonymous", "auth-anonymous-button"]) {
    $(id).disabled = false;
  }
  if (error) {
    $("auth-feedback").textContent = "Guest chat could not be started. Anonymous sign-in may be disabled.";
    showToast(`Guest chat unavailable: ${error.message}`);
    return;
  }
  session = data.session;
  currentUser = data.user;
  updateAuthPanel();
  await loadAccount();
  await refreshStatus();
  showToast("Guest chat started. No password or email is required.");
}

async function syncSession() {
  if (!supabase) return;
  const { data } = await supabase.auth.getSession();
  session = data.session;
  currentUser = data.session?.user || null;
  updateAuthPanel();
  if (currentUser) await loadAccount();
  await refreshStatus();
}

async function loadAccount() {
  if (!currentUser) return;
  const { data, error } = await supabase
    .from("profiles")
    .select("display_name,preferences")
    .eq("id", currentUser.id)
    .maybeSingle();
  if (error) {
    showToast(`Could not load profile: ${error.message}`);
    return;
  }
  const name = isAnonymousUser()
    ? "Guest"
    : data?.display_name || currentUser.email || "Your account";
  $("profile-name").textContent = name;
  $("profile-avatar").textContent = name.slice(0, 1).toUpperCase();
  const preferences = data?.preferences || {};
  $("tone-preference").value = preferences.tone || "balanced";
  $("verbosity-preference").value = preferences.verbosity || "balanced";
  await Promise.all([loadConversations(), loadWorkspace(), loadMemories()]);
}

async function savePreferences() {
  if (!currentUser) return;
  const preferences = {
    tone: $("tone-preference").value,
    verbosity: $("verbosity-preference").value,
  };
  const { error } = await supabase.from("profiles").update({ preferences }).eq("id", currentUser.id);
  if (error) showToast(`Preference update failed: ${error.message}`);
  else showToast("Preferences saved.");
}

async function loadConversations() {
  if (!currentUser) return;
  const { data, error } = await supabase
    .from("conversations")
    .select("id,title,updated_at")
    .eq("user_id", currentUser.id)
    .order("updated_at", { ascending: false })
    .limit(50);
  if (error) {
    showToast(`Could not load conversations: ${error.message}`);
    return;
  }
  const list = $("conversation-list");
  list.replaceChildren();
  for (const conversation of data || []) {
    const row = document.createElement("div");
    row.className = `conversation-entry${conversation.id === currentConversation ? " active" : ""}`;
    const open = document.createElement("button");
    open.type = "button";
    open.className = "conversation-entry";
    open.setAttribute("aria-label", `Open ${conversation.title}`);
    const icon = document.createElement("span");
    icon.textContent = "◷";
    const title = document.createElement("span");
    title.className = "conversation-title";
    title.textContent = conversation.title;
    open.append(icon, title);
    open.addEventListener("click", () => void selectConversation(conversation.id));
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "delete-conversation";
    remove.textContent = "×";
    remove.setAttribute("aria-label", `Delete ${conversation.title}`);
    remove.addEventListener("click", (event) => {
      event.stopPropagation();
      void deleteConversation(conversation.id);
    });
    row.append(open, remove);
    list.append(row);
  }
}

async function createConversation() {
  if (!currentUser || !session || busy) return;
  busy = true;
  const { data, error } = await supabase
    .from("conversations")
    .insert({ user_id: currentUser.id, title: "New conversation" })
    .select("id")
    .single();
  busy = false;
  if (error) {
    showToast(`Could not create conversation: ${error.message}`);
    return;
  }
  currentConversation = data.id;
  $("send-button").disabled = busy || !session;
  await loadConversations();
  await selectConversation(data.id);
}

async function selectConversation(id, resumeJobs = true) {
  if (!currentUser) return;
  currentConversation = id;
  const [{ data, error }, { data: jobData, error: jobError }] = await Promise.all([
    supabase
      .from("messages")
      .select("id,role,content,created_at")
      .eq("user_id", currentUser.id)
      .eq("conversation_id", id)
      .order("created_at", { ascending: true })
      .limit(200),
    supabase.from("chat_jobs")
      .select("id,input_message_id,state")
      .eq("user_id", currentUser.id)
      .eq("conversation_id", id)
      .in("state", ["queued", "processing", "failed"])
      .order("created_at", { ascending: false })
      .limit(100),
  ]);
  if (error) {
    showToast(`Could not restore conversation: ${error.message}`);
    return;
  }
  if (jobError) showToast(`Could not restore request status: ${jobError.message}`);
  renderMessages(data || [], jobData || []);
  await loadConversations();
  if (resumeJobs && workerIsActive(statusSnapshot)) await resumePendingJobs();
}

function renderMessages(messages, jobs = []) {
  const container = $("messages");
  container.replaceChildren();
  if (!messages.length) {
    const welcome = document.createElement("div");
    welcome.className = "welcome-panel";
    const icon = document.createElement("div");
    icon.className = "welcome-mark";
    icon.setAttribute("aria-hidden", "true");
    for (let i = 0; i < 3; i += 1) icon.append(document.createElement("span"));
    const eyebrow = document.createElement("p");
    eyebrow.className = "eyebrow";
    eyebrow.textContent = "READY WHEN YOU ARE";
    const heading = document.createElement("h2");
    heading.textContent = "What would you like to work through?";
    const description = document.createElement("p");
    description.textContent = "High3.0 runs Qwen3-14B directly on a temporary Actions runner. If the worker is offline, requests wait securely for a future session.";
    welcome.append(icon, eyebrow, heading, description);
    container.append(welcome);
    return;
  }
  const jobsByMessage = new Map(jobs.map((job) => [job.input_message_id, job]));
  for (const message of messages) {
    const row = document.createElement("article");
    row.className = `message-row ${message.role}`;
    const avatar = document.createElement("span");
    avatar.className = "message-avatar";
    avatar.textContent = message.role === "assistant" ? "H" : $("profile-avatar").textContent;
    const body = document.createElement("div");
    const meta = document.createElement("div");
    meta.className = "message-meta";
    meta.textContent = message.role === "assistant" ? "High3.0" : "You";
    const content = document.createElement("div");
    content.className = "message-content";
    content.textContent = message.content;
    body.append(meta, content);
    const job = message.role === "user" ? jobsByMessage.get(message.id) : null;
    if (job) {
      const progress = document.createElement("div");
      progress.className = "message-status";
      progress.textContent = job.state === "processing"
        ? "High3.0 is working on this request…"
        : job.state === "failed"
          ? "High3.0 could not process this request. You can try again."
          : workerIsActive(statusSnapshot)
            ? "Queued for the active worker session."
            : "Queued for a future worker session. Replies are not immediate.";
      body.append(progress);
    }
    row.append(avatar, body);
    container.append(row);
  }
  container.scrollTop = container.scrollHeight;
}

async function refreshConversationForWorker() {
  await selectConversation(currentConversation, false);
  await resumePendingJobs();
}

async function deleteConversation(id) {
  if (!window.confirm("Delete this conversation and its saved memory? This cannot be undone.")) return;
  const { error } = await supabase.from("conversations").delete().eq("id", id).eq("user_id", currentUser.id);
  if (error) {
    showToast(`Conversation deletion failed: ${error.message}`);
    return;
  }
  if (currentConversation === id) currentConversation = null;
  await loadConversations();
  if (!currentConversation && session) await createConversation();
}

async function submitMessage(event) {
  event.preventDefault();
  const content = $("message-input").value.trim();
  if (!content || !currentUser || !session || !currentConversation || busy) return;
  busy = true;
  $("send-button").disabled = true;
  $("message-input").disabled = true;
  const { data: message, error: messageError } = await supabase
    .from("messages")
    .insert({
      conversation_id: currentConversation,
      user_id: currentUser.id,
      role: "user",
      content,
    })
    .select("id")
    .single();
  if (messageError) {
    busy = false;
    $("message-input").disabled = false;
    $("send-button").disabled = !session || !currentConversation;
    showToast(`Message could not be saved: ${messageError.message}`);
    return;
  }
  const { error: jobError } = await supabase.from("chat_jobs").insert({
    conversation_id: currentConversation,
    user_id: currentUser.id,
    input_message_id: message.id,
    prompt: content,
  });
  if (jobError) {
    const { error: cleanupError } = await supabase.from("messages").delete().eq("id", message.id);
    busy = false;
    $("message-input").disabled = false;
    $("send-button").disabled = !session || !currentConversation;
    showToast(cleanupError
      ? `Request failed (${jobError.message}); unsent message cleanup also failed (${cleanupError.message}).`
      : `Request could not be queued: ${jobError.message}`);
    return;
  }
  $("message-input").value = "";
  $("message-input").disabled = false;
  busy = false;
  $("send-button").disabled = !session || !currentConversation;
  await loadConversations();
  await selectConversation(currentConversation, false);
  startJobPolling();
}

function startJobPolling() {
  if (!workerIsActive(statusSnapshot)) return;
  clearInterval(pollTimer);
  let attempts = 0;
  pollTimer = setInterval(async () => {
    if (!currentConversation || !currentUser) {
      clearInterval(pollTimer);
      return;
    }
    attempts += 1;
    const { data: jobs, error } = await supabase
      .from("chat_jobs")
      .select("id,state,error_code")
      .eq("user_id", currentUser.id)
      .eq("conversation_id", currentConversation)
      .order("created_at", { ascending: false })
      .limit(5);
    if (error) {
      clearInterval(pollTimer);
      showToast(`Could not check request status: ${error.message}`);
      return;
    }
    await selectConversation(currentConversation, false);
    const pending = (jobs || []).some((job) => job.state === "queued" || job.state === "processing");
    for (const job of jobs || []) {
      if (job.state === "failed" && !failedJobsShown.has(job.id)) {
        failedJobsShown.add(job.id);
        showToast("High3.0 could not process that request. Please try again during an active session.");
      }
    }
    if (!pending || attempts >= 360 || !workerIsActive(statusSnapshot)) clearInterval(pollTimer);
  }, 5000);
}

async function resumePendingJobs() {
  if (!currentUser || !currentConversation || !workerIsActive(statusSnapshot)) return;
  const { data, error } = await supabase.from("chat_jobs").select("id,state")
    .eq("user_id", currentUser.id)
    .eq("conversation_id", currentConversation)
    .in("state", ["queued", "processing"])
    .limit(1);
  if (error) {
    showToast(`Could not check queued requests: ${error.message}`);
    return;
  }
  if (data?.length) startJobPolling();
}

function formatQuota(bytes) {
  return `${(bytes / GiB).toFixed(2)} / 1.00 GiB`;
}

async function loadWorkspace() {
  if (!currentUser) return;
  const { error: cleanupError } = await supabase.rpc("cleanup_workspace_reservations");
  if (cleanupError) showToast(`Could not reconcile workspace uploads: ${cleanupError.message}`);
  const [usageResult, filesResult] = await Promise.all([
    supabase.rpc("high3_workspace_usage"),
    supabase.from("workspace_files")
      .select("id,storage_key,display_name,byte_size")
      .eq("user_id", currentUser.id)
      .eq("state", "uploaded")
      .order("created_at", { ascending: false })
      .limit(500),
  ]);
  if (usageResult.error) showToast(`Workspace usage unavailable: ${usageResult.error.message}`);
  else {
    const usage = Array.isArray(usageResult.data) ? usageResult.data[0] : usageResult.data;
    if (usage) {
      const used = Number(usage.used_bytes) + Number(usage.reserved_bytes);
      $("workspace-usage").textContent = formatQuota(used);
      $("workspace-progress").style.width = `${Math.min(100, used / Number(usage.quota_bytes) * 100)}%`;
    }
  }
  if (filesResult.error) {
    showToast(`Workspace files unavailable: ${filesResult.error.message}`);
    return;
  }
  const list = $("workspace-files");
  list.replaceChildren();
  for (const file of filesResult.data || []) {
    const row = document.createElement("div");
    row.className = "workspace-file";
    const open = document.createElement("a");
    open.href = "#";
    open.textContent = file.display_name;
    open.title = `${file.display_name} (${bytesToGB(Number(file.byte_size))})`;
    open.addEventListener("click", async (event) => {
      event.preventDefault();
      const { data, error } = await supabase.storage.from("high3-workspaces")
        .createSignedUrl(file.storage_key, 60, { download: file.display_name });
      if (error) showToast(`File download failed: ${error.message}`);
      else {
        open.href = data.signedUrl;
        open.target = "_blank";
        open.rel = "noopener noreferrer";
        open.click();
      }
    }, { once: true });
    const remove = document.createElement("button");
    remove.type = "button";
    remove.textContent = "×";
    remove.setAttribute("aria-label", `Delete ${file.display_name}`);
    remove.addEventListener("click", async () => {
      if (!window.confirm(`Permanently delete ${file.display_name}?`)) return;
      const { error } = await supabase.storage.from("high3-workspaces").remove([file.storage_key]);
      if (error) showToast(`File deletion failed: ${error.message}`);
      else await loadWorkspace();
    });
    row.append(open, remove);
    list.append(row);
  }
}

async function uploadWorkspaceFile(event) {
  const file = event.target.files?.[0];
  event.target.value = "";
  if (!file || !currentUser) return;
  if (file.size < 1 || file.size > 100 * 1024 * 1024) {
    showToast("Choose a non-empty file of 100 MB or less.");
    return;
  }
  const { data: path, error: reserveError } = await supabase.rpc("reserve_workspace_upload", {
    p_display_name: file.name,
    p_byte_size: file.size,
  });
  if (reserveError) {
    showToast(`Upload reservation failed: ${reserveError.message}`);
    return;
  }
  const { error: uploadError } = await supabase.storage.from("high3-workspaces").upload(path, file, {
    upsert: false,
    contentType: file.type || "application/octet-stream",
  });
  if (uploadError) {
    showToast(`Upload failed; its reservation expires automatically: ${uploadError.message}`);
    return;
  }
  const { error: finalizeError } = await supabase.rpc("finalize_workspace_upload", { p_storage_key: path });
  if (finalizeError) {
    showToast(`File uploaded but usage could not be finalized: ${finalizeError.message}`);
    return;
  }
  showToast("File uploaded to your private workspace.");
  await loadWorkspace();
}

async function loadMemories() {
  if (!currentUser) return;
  const { data, count, error } = await supabase.from("memories").select("content", { count: "exact" })
    .eq("user_id", currentUser.id).order("updated_at", { ascending: false }).limit(5);
  if (error) showToast(`Saved memory could not be loaded: ${error.message}`);
  $("clear-memory").disabled = !count;
  $("clear-memory").title = error ? "Memory could not be checked" : `${count || 0} saved memory item(s)`;
  const list = $("memory-list");
  list.replaceChildren();
  for (const row of data || []) {
    const item = document.createElement("span");
    item.textContent = row.content;
    list.append(item);
  }
  if (!data?.length) list.textContent = error ? "Memory unavailable." : "No saved memories.";
  if ((count || 0) > (data || []).length) {
    const more = document.createElement("span");
    more.textContent = `Showing ${(data || []).length} of ${count} saved items.`;
    list.append(more);
  }
}

async function clearMemories() {
  if (!currentUser) return;
  if (!window.confirm("Delete all saved memory for your account? This cannot be undone.")) return;
  const { data: removed, error } = await supabase.rpc("clear_high3_memories");
  if (error) showToast(`Memory deletion failed: ${error.message}`);
  else {
    showToast(removed ? "Saved memory deleted." : "There was no saved memory to clear.");
    await loadMemories();
  }
}

async function signOut() {
  const { error } = await supabase.auth.signOut();
  if (error) {
    showToast(`Sign out failed: ${error.message}`);
    return;
  }
  session = null;
  currentUser = null;
  currentConversation = null;
  clearInterval(pollTimer);
  await refreshStatus();
}

async function requestAccountDeletion() {
  if (!currentUser) return;
  const confirmed = window.confirm(
    "Request permanent deletion of your High3.0 account, conversations, memories, and workspace files? " +
    "The request is processed by the next scheduled worker session."
  );
  if (!confirmed) return;
  const { error } = await supabase.from("account_deletion_requests").insert({ user_id: currentUser.id });
  if (error) {
    showToast(`Account deletion request failed: ${error.message}`);
    return;
  }
  showToast("Account deletion is queued. Your private data will be removed when the worker next runs.");
  await signOut();
}

function toggleSidebar() {
  const sidebar = document.querySelector(".sidebar");
  const open = sidebar.classList.toggle("mobile-open");
  $("sidebar-toggle").setAttribute("aria-expanded", String(open));
}

function expandOfflineAuth() {
  authExpanded = true;
  document.body.classList.add("auth-expanded");
  views.auth.hidden = false;
  updateAuthPanel();
  selectAuthMode("signin");
}

function initialize() {
  if (config.supabaseUrl && config.supabaseAnonKey) {
    supabase = createClient(config.supabaseUrl, config.supabaseAnonKey, {
      auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true },
    });
    supabase.auth.onAuthStateChange((_event, nextSession) => {
      session = nextSession;
      currentUser = nextSession?.user || null;
      if (currentUser) void loadAccount().then(() => refreshStatus());
      else void refreshStatus();
    });
  }
  $("signin-tab").addEventListener("click", () => selectAuthMode("signin"));
  $("signup-tab").addEventListener("click", () => selectAuthMode("signup"));
  $("auth-form").addEventListener("submit", (event) => void submitAuth(event));
  $("continue-anonymous").addEventListener("click", () => void startAnonymousChat());
  $("auth-anonymous-button").addEventListener("click", () => void startAnonymousChat());
  $("offline-auth-toggle").addEventListener("click", expandOfflineAuth);
  $("auth-signout-button").addEventListener("click", () => void signOut());
  $("auth-clear-memory-button").addEventListener("click", () => void clearMemories());
  $("auth-delete-account-button").addEventListener("click", () => void requestAccountDeletion());
  $("chat-form").addEventListener("submit", (event) => void submitMessage(event));
  $("signout-button").addEventListener("click", () => void signOut());
  $("delete-account-button").addEventListener("click", () => void requestAccountDeletion());
  $("sidebar-toggle").addEventListener("click", toggleSidebar);
  $("new-conversation").addEventListener("click", () => {
    document.querySelector(".sidebar").classList.remove("mobile-open");
    $("sidebar-toggle").setAttribute("aria-expanded", "false");
    void createConversation();
  });
  $("tone-preference").addEventListener("change", () => void savePreferences());
  $("verbosity-preference").addEventListener("change", () => void savePreferences());
  $("workspace-upload").addEventListener("change", (event) => void uploadWorkspaceFile(event));
  $("clear-memory").addEventListener("click", () => void clearMemories());
  if (!supabase) renderStatus(null);
  else void syncSession();
  setInterval(() => void refreshStatus(), 20000);
}

initialize();
