from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from app.config import settings
from app.jd_fetcher import hydrate_job_from_url
from app.pipeline_service import process_single_job
from app.schemas import JobIngestRequest, JobIngestResponse

app = FastAPI(title="AI Career Matcher Ingestion API", version="1.0.0")


@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "ai-career-matcher",
        "alert_email_configured": bool(settings.job_alert_email),
    }


@app.post("/jobs/ingest", response_model=JobIngestResponse)
async def ingest_job(req: JobIngestRequest):
    job_title = req.job_title
    company = req.company
    job_url = req.job_url
    jd_text = req.jd_text
    jd_hydrated = False

    if (
        job_url.strip().lower().startswith(("http://", "https://"))
        and len(jd_text.strip()) < 800
    ):
        hydrated = await hydrate_job_from_url(
            job_url=job_url,
            job_title=job_title,
            company=company,
            jd_text=jd_text,
        )
        job_title = hydrated["job_title"]
        company = hydrated["company"]
        job_url = hydrated["job_url"]
        jd_text = hydrated["jd_text"]
        jd_hydrated = hydrated["jd_hydrated"]

    return await process_single_job(
        job_title=job_title,
        company=company,
        job_url=job_url,
        jd_text=jd_text,
        source=req.source,
        skip_if_seen=req.skip_if_seen,
        jd_hydrated=jd_hydrated,
    )


@app.get("/submit", response_class=HTMLResponse)
def submit_form():
    return """
    <!doctype html>
    <html>
    <head><meta charset="utf-8"><title>Career Matcher Manual Input</title></head>
    <body style="font-family: sans-serif; max-width: 760px; margin: 32px auto;">
      <h2>Manual Job / JD Matcher (&gt;=70 Auto CV &amp; Intro)</h2>
      <form id="f">
        <p><label>Job Title:<br><input name="job_title" required style="width:100%"></label></p>
        <p><label>Company:<br><input name="company" value="Unknown Company" style="width:100%"></label></p>
        <p><label>Job URL:<br><input name="job_url" required style="width:100%"></label></p>
        <p><label>JD Text (paste full JD here):<br><textarea name="jd_text" rows="10" required style="width:100%"></textarea></label></p>
        <p><label><input type="checkbox" name="skip_if_seen" checked> Skip if already in Redis</label></p>
        <button type="submit">Analyze &amp; Ingest</button>
      </form>
      <div id="result-sections" style="display:none; margin-top:20px;">
        <div id="summary-bar" style="padding:10px 12px; background:#eef4ff; border-left:4px solid #2b6cb0; margin-bottom:14px;"></div>

        <section style="border:1px solid #ddd; border-radius:6px; padding:12px; margin-bottom:12px;">
          <h3 style="margin:0 0 8px 0;">Missing Skills</h3>
          <ul id="missing-skills-list" style="margin:0; padding-left:20px;"></ul>
        </section>

        <section style="border:1px solid #f5c2c7; background:#fff5f5; border-radius:6px; padding:12px; margin-bottom:12px;">
          <h3 style="margin:0 0 8px 0; color:#842029;">Workload Red Flags</h3>
          <ul id="red-flags-list" style="margin:0; padding-left:20px;"></ul>
        </section>

        <section style="border:1px solid #ddd; border-radius:6px; padding:12px; margin-bottom:12px;">
          <h3 style="margin:0 0 8px 0;">Interview Probing Questions</h3>
          <ol id="probing-questions-list" style="margin:0; padding-left:20px;"></ol>
        </section>

        <section style="border:1px solid #ddd; border-radius:6px; padding:12px; margin-bottom:12px;">
          <h3 style="margin:0 0 8px 0;">CV Adjustments</h3>
          <pre id="cv-adjustments" style="margin:0; white-space:pre-wrap; font-family:inherit;"></pre>
        </section>

        <section style="border:1px solid #ddd; border-radius:6px; padding:12px; margin-bottom:12px;">
          <h3 style="margin:0 0 8px 0;">Application Intro</h3>
          <pre id="application-intro" style="margin:0; white-space:pre-wrap; font-family:inherit;"></pre>
        </section>
      </div>

      <details style="margin-top:16px;">
        <summary style="cursor:pointer;">Raw JSON Response</summary>
        <pre id="out" style="background:#f4f4f4; padding:12px; margin-top:8px; white-space:pre-wrap;"></pre>
      </details>

      <script>
        function renderList(elId, items, emptyText) {
          const el = document.getElementById(elId);
          el.innerHTML = "";
          if (!Array.isArray(items) || items.length === 0) {
            const li = document.createElement("li");
            li.textContent = emptyText;
            li.style.color = "#666";
            el.appendChild(li);
            return;
          }
          for (const item of items) {
            const li = document.createElement("li");
            li.textContent = item;
            el.appendChild(li);
          }
        }

        document.getElementById("f").addEventListener("submit", async (e) => {
          e.preventDefault();
          const fd = new FormData(e.target);
          const payload = {
            job_title: fd.get("job_title"),
            company: fd.get("company"),
            job_url: fd.get("job_url"),
            jd_text: fd.get("jd_text"),
            source: "manual_web",
            skip_if_seen: fd.get("skip_if_seen") === "on"
          };
          const res = await fetch("/jobs/ingest", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify(payload)
          });
          const data = await res.json();
          document.getElementById("out").textContent = JSON.stringify(data, null, 2);

          const sections = document.getElementById("result-sections");
          sections.style.display = "block";
          const scoreText = data.match_score !== undefined ? ` | Match Score: ${data.match_score}` : "";
          document.getElementById("summary-bar").textContent = `Status: ${data.status || "unknown"}${scoreText}`;

          renderList("missing-skills-list", data.missing_skills, "None");
          renderList("red-flags-list", data.workload_red_flags, "None detected");
          renderList("probing-questions-list", data.interview_probing_questions, "None generated");
          document.getElementById("cv-adjustments").textContent = data.cv_adjustments || "N/A";
          document.getElementById("application-intro").textContent = data.application_intro || "N/A";
        });
      </script>
    </body>
    </html>
    """