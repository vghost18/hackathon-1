"""Chat-first Streamlit experience for DocuMind."""
from __future__ import annotations
import json
import io
import math
import os
import base64
import zipfile
import webbrowser
from dataclasses import replace
import pandas as pd
import streamlit as st
from idp_assistant.storage import ingest_document,list_documents,get_document,extraction,save_correction,log_plugin,DocumentError
from idp_assistant.processing import process_document
from idp_assistant.intelligence import answer,IntelligenceError
from idp_assistant.exporters import all_exports

def _normalized_for_snapshot(value):
    """Create a stable, JSON-serializable structure for dirty-check snapshots."""
    if isinstance(value, dict):
        return {str(k): _normalized_for_snapshot(v) for k, v in sorted(value.items(), key=lambda item: str(item[0]))}
    if isinstance(value, list):
        return [_normalized_for_snapshot(v) for v in value]
    if isinstance(value, tuple):
        return [_normalized_for_snapshot(v) for v in value]
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return round(value, 10)
    if hasattr(value, "item"):
        try:
            return _normalized_for_snapshot(value.item())
        except Exception:
            return str(value)
    return value

def _snapshot(value):
    return json.dumps(_normalized_for_snapshot(value), sort_keys=True, separators=(",", ":"), default=str)

def _init():
    st.session_state.setdefault("view","Chat"); st.session_state.setdefault("messages",[]); st.session_state.setdefault("document_id",None); st.session_state.setdefault("batch_document_ids",[]); st.session_state.setdefault("session_document_ids",[]); st.session_state.setdefault("reset_nonce",0); st.session_state.setdefault("analysis_error",None); st.session_state.setdefault("local_mode",False); st.session_state.setdefault("force_fresh_ingest",False)

def _reset_session():
    """Clear transient conversation state and force fresh ingestion on next upload."""
    for key in list(st.session_state):
        if key.startswith(("json_", "table_", "format_", "active_document_")):
            del st.session_state[key]
    st.session_state.messages=[]
    st.session_state.document_id=None
    st.session_state.batch_document_ids=[]
    st.session_state.session_document_ids=[]
    st.session_state.view="Chat"
    st.session_state.force_fresh_ingest=True
    st.session_state.reset_nonce=st.session_state.get("reset_nonce",0)+1

def _background_css_url() -> str | None:
    image_path=os.getenv("APP_BG_IMAGE_PATH","assets/background.jpg").strip()
    if not image_path:
        return None
    try:
        ext=os.path.splitext(image_path)[1].lower()
        mime="image/png" if ext==".png" else "image/jpeg"
        with open(image_path,"rb") as file:
            encoded=base64.b64encode(file.read()).decode("ascii")
        return f"data:{mime};base64,{encoded}"
    except Exception:
        return None

def _style():
    bg_url=_background_css_url()
    background_layer=(f'url("{bg_url}") center center / cover no-repeat fixed,' if bg_url else "")
    st.markdown("""<style>
    :root{
      --bg-1:#0b1020;
      --bg-2:#121c36;
      --bg-3:#1a2647;
      --glass:rgba(255,255,255,.08);
      --glass-strong:rgba(255,255,255,.12);
      --glass-soft:rgba(255,255,255,.05);
      --glass-border:rgba(255,255,255,.16);
      --text:#e8eefc;
      --muted:#b5c2df;
      --accent:#7fa3ff;
      --accent-2:#6fd4c5;
      --danger:#f2a2ad;
      --warning:#f5d08a;
      --success:#8ee0b3;
      --shadow:0 10px 28px rgba(5,10,24,.32);
      --radius-xl:18px;
      --radius-lg:14px;
      --radius-md:12px;
    }

    .stApp{
      background:
        linear-gradient(rgba(9,14,28,.70), rgba(9,14,28,.76)),
        __DOCUMIND_BG_LAYER__
        radial-gradient(1100px 560px at 10% 0%, rgba(111,150,255,.18), transparent 58%),
        radial-gradient(920px 480px at 94% 10%, rgba(96,211,195,.12), transparent 56%),
        linear-gradient(145deg,var(--bg-1),var(--bg-2) 54%,var(--bg-3));
      color:var(--text);
    }

    .main .block-container{
      padding-top:1.2rem;
      padding-bottom:1.6rem;
    }

    [data-testid="stSidebar"]{
      background:linear-gradient(180deg, rgba(15,23,42,.78), rgba(23,34,59,.70));
      border-right:1px solid rgba(255,255,255,.10);
      backdrop-filter: blur(14px) saturate(122%);
      -webkit-backdrop-filter: blur(14px) saturate(122%);
    }
    [data-testid="stSidebar"] *{color:var(--text)!important;}

    .hero{
      padding:1rem 1rem .72rem;
      border-radius:var(--radius-xl);
      margin-bottom:.7rem;
      background:linear-gradient(145deg, var(--glass-strong), var(--glass-soft));
      border:1px solid var(--glass-border);
      box-shadow:var(--shadow);
      backdrop-filter: blur(12px) saturate(126%);
      -webkit-backdrop-filter: blur(12px) saturate(126%);
    }
    .hero h1{
      margin:0;
      color:var(--text);
      font-weight:700;
      letter-spacing:.15px;
      font-size:1.72rem;
    }
    .hero p{
      color:var(--muted);
      font-size:1rem;
      margin:.36rem 0 0;
      line-height:1.42;
    }

    .doc-chip{
      padding:.64rem .9rem;
      border-radius:var(--radius-md);
      background:linear-gradient(145deg, rgba(127,163,255,.16), rgba(111,212,197,.10));
      color:var(--text);
      border:1px solid rgba(255,255,255,.20);
      font-weight:600;
      box-shadow:0 6px 18px rgba(8,16,38,.28);
      backdrop-filter: blur(9px) saturate(124%);
      -webkit-backdrop-filter: blur(9px) saturate(124%);
    }

    [data-testid="stChatMessage"]{
      border-radius:var(--radius-lg);
      background:linear-gradient(145deg, rgba(255,255,255,.085), rgba(255,255,255,.045));
      border:1px solid rgba(255,255,255,.15);
      box-shadow:0 6px 18px rgba(6,12,29,.22);
      backdrop-filter: blur(9px) saturate(116%);
      -webkit-backdrop-filter: blur(9px) saturate(116%);
    }

    [data-testid="stExpander"]{
      border:1px solid rgba(255,255,255,.14)!important;
      border-radius:var(--radius-lg)!important;
      background:linear-gradient(145deg, rgba(255,255,255,.075), rgba(255,255,255,.035))!important;
      box-shadow:0 8px 20px rgba(7,13,31,.20)!important;
      backdrop-filter: blur(10px) saturate(116%);
      -webkit-backdrop-filter: blur(10px) saturate(116%);
    }

    [data-testid="stDataFrame"], [data-testid="stTable"]{
      border-radius:var(--radius-md);
      border:1px solid rgba(255,255,255,.14);
      overflow:hidden;
      box-shadow:0 6px 16px rgba(7,12,28,.18);
      background:rgba(13,20,40,.28);
    }

    .stButton>button, .stDownloadButton>button{
      border-radius:var(--radius-md);
      border:1px solid rgba(255,255,255,.20);
      background:linear-gradient(145deg, rgba(127,163,255,.82), rgba(111,212,197,.76));
      color:#09122a;
      font-weight:700;
      letter-spacing:.1px;
      box-shadow:0 7px 16px rgba(24,40,82,.33);
      transition:transform .16s ease, box-shadow .16s ease, filter .16s ease;
    }
    .stButton>button:hover, .stDownloadButton>button:hover{
      transform:translateY(-1px);
      box-shadow:0 10px 20px rgba(24,40,82,.39);
      filter:brightness(1.02);
    }

    .stLinkButton>a{
      border-radius:var(--radius-md)!important;
      border:1px solid rgba(255,255,255,.20)!important;
      background:linear-gradient(145deg, rgba(127,163,255,.24), rgba(111,212,197,.18))!important;
      color:var(--text)!important;
      font-weight:600!important;
      box-shadow:0 6px 14px rgba(15,24,50,.24);
    }

    .stTextInput input,
    .stTextArea textarea,
    .stSelectbox div[data-baseweb="select"]>div,
    .stNumberInput input{
      background:rgba(255,255,255,.09)!important;
      border:1px solid rgba(255,255,255,.17)!important;
      color:var(--text)!important;
      border-radius:var(--radius-md)!important;
      backdrop-filter: blur(8px) saturate(114%);
      -webkit-backdrop-filter: blur(8px) saturate(114%);
    }
    .stTextInput input::placeholder,
    .stTextArea textarea::placeholder{
      color:#9fb0d4!important;
    }

    .stTabs [role="tablist"]{
      gap:.34rem;
      border-bottom:1px solid rgba(255,255,255,.14);
    }
    .stTabs [role="tab"]{
      border-radius:10px 10px 0 0;
      background:rgba(255,255,255,.06);
      color:var(--text);
      border:1px solid rgba(255,255,255,.13);
      border-bottom:0;
      padding:.4rem .78rem;
    }
    .stTabs [aria-selected="true"]{
      background:linear-gradient(145deg, rgba(127,163,255,.22), rgba(111,212,197,.16));
      color:#f5f8ff;
    }

    .stAlert{
      border-radius:12px!important;
      border:1px solid rgba(255,255,255,.18)!important;
      backdrop-filter: blur(8px) saturate(112%);
      -webkit-backdrop-filter: blur(8px) saturate(112%);
    }

    .stMarkdown, label, p, span, div{color:var(--text);}
    .stCaption{color:var(--muted)!important;}

    @supports not ((backdrop-filter: blur(2px))){
      [data-testid="stSidebar"], .hero, [data-testid="stChatMessage"], [data-testid="stExpander"]{
        background:rgba(18,28,52,.90)!important;
      }
    }
    </style>""".replace("__DOCUMIND_BG_LAYER__", background_layer),unsafe_allow_html=True)

def _sidebar(settings):
    with st.sidebar:
        st.markdown("## ◈ DocuMind")
        st.caption("Document intelligence, in one conversation.")
        if st.button("＋ New conversation", width="stretch"):
            st.session_state.messages=[]; st.session_state.document_id=None; st.session_state.view="Chat"; st.rerun()
        if st.button("↺ Reset session", width="stretch", help="Clear the current document, chat, extraction tables, and selections. Stored documents remain in the library."):
            _reset_session()
            st.rerun()
        st.divider()
        if st.button("💬 Chat", width="stretch"): st.session_state.view="Chat"; st.rerun()
        if st.button("▣ Document library", width="stretch"): st.session_state.view="Library"; st.rerun()
        if settings.axet_agent_url:
            st.link_button("🤖 DocuMind Agent", url=settings.axet_agent_url, use_container_width=True)
        st.divider()
        st.session_state.local_mode=st.toggle("LOCAL",value=st.session_state.get("local_mode",False),help="Run extraction locally and disable chat.")
        provider=(settings.model_provider or "openai").lower()
        if provider=="openai":
            st.success("OpenAI ready") if settings.openai_configured else st.info("OpenAI key not set")
            st.caption(f"Provider: OpenAI · Model: {settings.openai_model}")
        else:
            st.success("Gemini ready") if settings.gemini_configured else st.info("Gemini key not set")
            st.caption(f"Provider: Gemini · Model: {settings.gemini_model}")

def _session_documents(db):
    """Return only documents uploaded during this browser session."""
    allowed=set(st.session_state.get("session_document_ids",[]))
    return [doc for doc in list_documents(db) if doc["id"] in allowed]

def _document_picker(db):
    docs=_session_documents(db)
    if not docs: return None
    options={f"{d['filename']}  ·  {d['page_count']} pages  ·  {d['processing_status']}":d["id"] for d in docs}
    labels=["— No active document —",*options]
    current=next((i+1 for i,x in enumerate(options.values()) if x==st.session_state.document_id),0)
    label=st.selectbox("Active document",labels,index=current,key=f"active_document_{st.session_state.reset_nonce}")
    if label==labels[0]:
        st.session_state.document_id=None
        return None
    st.session_state.document_id=options[label]
    return get_document(db,options[label])

def _upload(settings,db):
    with st.expander("Attach documents",expanded=not st.session_state.document_id):
        files=st.file_uploader("Up to 3 PDFs, images, or DOCX files",type=["pdf"],accept_multiple_files=True,label_visibility="collapsed")
        over_limit=bool(files) and len(files)>3
        file_over_10mb=next((f for f in (files or []) if getattr(f,"size",0)>10*1024*1024),None)
        if over_limit:
            st.warning("You selected more than 3 documents. Please keep only 3 before adding.")
        if file_over_10mb:
            st.warning(f"'{file_over_10mb.name}' exceeds 10 MB. Please upload files of 10 MB or less.")
        add_clicked=st.button("Add documents to conversation",type="primary",disabled=over_limit or bool(file_over_10mb))
        if files and add_clicked:
            if len(files)>3:
                st.warning("You selected more than 3 documents. Please keep only 3 before adding."); return
            if file_over_10mb:
                st.warning(f"'{file_over_10mb.name}' exceeds 10 MB. Please upload files of 10 MB or less."); return
            added=[]
            try:
                for file in files:
                    file_bytes=file.getvalue()
                    if not file_bytes.startswith(b"%PDF-"):
                        st.warning(f"'{file.name}' is not a valid PDF file (signature mismatch). Please upload a real PDF.")
                        return
                    doc,duplicate=ingest_document(db,settings.data_dir,file.name,file_bytes,reuse_existing=not st.session_state.get("force_fresh_ingest",False))
                    added.append((doc,duplicate))
                st.session_state.session_document_ids.extend(doc["id"] for doc,_ in added if doc["id"] not in st.session_state.session_document_ids)
                st.session_state.document_id=added[0][0]["id"]; st.session_state.batch_document_ids=[doc["id"] for doc,_ in added]
                st.session_state.setdefault("export_dirty_docs",{})
                for doc,_ in added:
                    st.session_state.export_dirty_docs[str(doc["id"])]=False
                names=", ".join(f"**{doc['filename']}**" for doc,_ in added)
                st.session_state.messages.append({"role":"assistant","content":f"I attached {names}. You can analyze this batch together or select one as the active document."})
                st.session_state.force_fresh_ingest=False
                st.rerun()
            except DocumentError as exc: st.error(str(exc))

def _analysis(settings,db,doc):
    if not doc: return
    if st.session_state.get("analysis_error"):
        st.error(st.session_state["analysis_error"])
    left,right=st.columns([3,1])
    doc_type=doc.get("document_type") or "Type not identified yet"
    extraction_value=extraction(db,doc["id"])
    confidence_text=""
    if extraction_value and isinstance(extraction_value,dict):
        raw_confidence=extraction_value.get("confidence")
        try:
            if raw_confidence is not None:
                confidence_text=f" · {float(raw_confidence)*100:.0f}%"
        except Exception:
            confidence_text=""
    with left: st.markdown(f"<div class='doc-chip'>📄 {doc['filename']} · {doc['page_count']} pages · {doc['processing_status']} · <b>{doc_type}{confidence_text}</b></div>",unsafe_allow_html=True)
    with right:
        batch_ids=st.session_state.batch_document_ids
        analyze_label=f"Analyze all {len(batch_ids)} documents" if len(batch_ids)>1 else "Analyze document"
        provider=(settings.model_provider or "openai").lower()
        analysis_configured=True if st.session_state.get("local_mode") else (settings.openai_configured if provider=="openai" else settings.gemini_configured)
        if st.button(analyze_label, disabled=not analysis_configured, width="stretch"):
            st.session_state.analysis_error=None
            ids=batch_ids if len(batch_ids)>1 else [doc["id"]]
            failures=[]
            try:
                with st.spinner(f"Reading and extracting {len(ids)} document{'s' if len(ids)>1 else ''}..."):
                    results=[]
                    local_settings=settings
                    if st.session_state.get("local_mode"):
                        local_settings=replace(settings,local_mode=True)
                    for document_id in ids:
                        try: results.append((get_document(db,document_id),process_document(local_settings,db,get_document(db,document_id))))
                        except IntelligenceError as exc: failures.append(str(exc))
                if results:
                    names=", ".join(f"**{item[0]['filename']}** ({item[1].get('document_type','Other')})" for item in results)
                    st.session_state.messages.append({"role":"assistant","content":f"Analysis complete for {names}. Each document is shown in its own output tab below."})
                if failures:
                    st.session_state.analysis_error="Some documents could not be analyzed: "+"; ".join(failures)
                st.rerun()
            except IntelligenceError as exc:
                st.session_state.analysis_error=str(exc)
                st.rerun()
    provider=(settings.model_provider or "openai").lower()
    if st.session_state.get("local_mode"):
        st.caption("LOCAL mode is ON: analysis runs without Gemini/OpenAI; chat is disabled.")
    else:
        if provider=="openai" and not settings.openai_configured:
            st.caption("Add OPENAI_API_KEY in .env, then restart the app to enable analysis.")
        if provider=="gemini" and not settings.gemini_configured:
            st.caption("Add GEMINI_API_KEY in .env, then restart the app to enable analysis.")

def _workspace(settings,db,doc):
    if not doc: return
    value=extraction(db,doc["id"])
    if not value: return
    st.subheader("Structured extraction")
    sections=value.get("sections",{})
    if isinstance(sections,dict) and sections:
        section_tabs=st.tabs([str(name).replace("_"," ").title() for name in sections])
        for tab,(name,content) in zip(section_tabs,sections.items()):
            with tab:
                if isinstance(content,list):
                    rows=[]
                    for item in content:
                        rows.append(item if isinstance(item,dict) else {"Value":item})
                    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
                elif isinstance(content,dict):
                    st.dataframe(pd.DataFrame([{"Key":key,"Value":item} for key,item in content.items()]), width="stretch", hide_index=True)
                else:
                    st.write(content)
    fields=value.get("fields",{})
    if isinstance(fields,dict):
        field_rows=[
            {
                "Field":key,
                "Value":item.get("value",item) if isinstance(item,dict) else item,
                "Source page":item.get("source_page","") if isinstance(item,dict) else "",
            }
            for key,item in fields.items()
        ]
    else:
        field_rows=[
            {
                "Field":item.get("field_name",item.get("name","")),
                "Value":item.get("value",""),
                "Source page":item.get("source_page",""),
            }
            for item in fields if isinstance(item,dict)
        ]
    if field_rows:
        validation_issues=value.get("validation_issues",[]) if isinstance(value,dict) else []
        issue_map={}
        for issue in validation_issues if isinstance(validation_issues,list) else []:
            key=str(issue.get("field","")).strip()
            if key:
                issue_map.setdefault(key,[]).append(issue)
        display_rows=[]
        for row in field_rows:
            field_name=str(row.get("Field",""))
            issues=issue_map.get(field_name,[])
            issue_summary=" | ".join(str(item.get("message","")) for item in issues if item.get("message"))
            severity_rank={"error":2,"warning":1}
            worst=max((severity_rank.get(str(item.get("severity","")).lower(),0) for item in issues),default=0)
            flag="⚠ Error" if worst==2 else ("⚠ Warning" if worst==1 else "")
            display_rows.append({**row,"Review":flag,"Issue":issue_summary})
        st.dataframe(pd.DataFrame(display_rows), width="stretch", hide_index=True)
    tables=value.get("tables",[])
    for table_index,table in enumerate(tables if isinstance(tables,list) else []):
        if not isinstance(table,dict):
            continue
        columns=table.get("columns") or table.get("headers") or []
        rows=table.get("rows") or []
        if rows and isinstance(rows[0],list):
            rows=[dict(zip(columns,row)) for row in rows]
        st.markdown(f"**{table.get('name') or table.get('table_name') or f'Table {table_index+1}'}**")
        st.dataframe(pd.DataFrame(rows, columns=columns or None), width="stretch", hide_index=True)
    validation_issues=value.get("validation_issues",[]) if isinstance(value,dict) else []
    if validation_issues:
        error_count=sum(1 for issue in validation_issues if str(issue.get("severity","")).lower()=="error")
        warning_count=sum(1 for issue in validation_issues if str(issue.get("severity","")).lower()=="warning")
        st.error(f"Validation issues found: {error_count} error(s), {warning_count} warning(s). Review before publishing.")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Severity":str(issue.get("severity","")).title(),
                        "Field":issue.get("field",""),
                        "Issue":issue.get("message",""),
                        "Source page":issue.get("source_page",""),
                        "Detected value":issue.get("actual",""),
                        "Expected value":issue.get("expected",""),
                        "Confidence":issue.get("confidence",""),
                    }
                    for issue in validation_issues
                ]
            ),
            width="stretch",
            hide_index=True,
        )
    else:
        st.success("No validation issues detected.")
    with st.expander("Native extraction"):
        st.code(json.dumps(value,indent=2),language="json")
    with st.expander("Export or send"):
        st.session_state.setdefault("export_dirty_docs",{})
        st.session_state.setdefault("last_saved_export_snapshot",{})
        st.session_state.setdefault("saved_correction_snapshot",{})
        st.session_state.setdefault("export_edit_buffers",{})
        st.session_state.setdefault("export_dirty_state",{})
        st.session_state.setdefault("export_saved_notice",{})
        doc_key=str(doc["id"])
        latest_value=extraction(db,doc["id"])
        latest_snapshot=_snapshot(latest_value)
        if doc_key not in st.session_state.export_edit_buffers:
            st.session_state.last_saved_export_snapshot[doc_key]=latest_snapshot
            st.session_state.saved_correction_snapshot[doc_key]=latest_snapshot
            st.session_state.export_edit_buffers[doc_key]=json.loads(json.dumps(latest_value))
            st.session_state.export_dirty_docs[doc_key]=False
            st.session_state.export_dirty_state[doc_key]=False
        editable_value=json.loads(json.dumps(st.session_state.export_edit_buffers.get(doc_key,latest_value)))
        st.caption("Edit extracted fields below and save. Download and Outlook use the saved JSON extraction.")
        fields_df=pd.DataFrame([
            {
                "Field":key,
                "Value":item.get("value",item) if isinstance(item,dict) else item,
                "Source page":item.get("source_page","") if isinstance(item,dict) else "",
            }
            for key,item in editable_value.get("fields",{}).items()
        ])
        edited_fields_df=st.data_editor(fields_df, num_rows="dynamic", width="stretch", key=f"preview_json_fields_{doc['id']}")
        rebuilt_fields={}
        for _,row in edited_fields_df.iterrows():
            field_name=str(row.get("Field","")).strip()
            if not field_name:
                continue
            rebuilt_fields[field_name]={"value":row.get("Value",""),"source_page":row.get("Source page","")}
        editable_value["fields"]=rebuilt_fields
        formats={"JSON":"extraction.json","CSV":"extraction.csv","Excel":"extraction.xlsx","API Payload":"api_payload.json","ZIP":"all_exports.zip"}
        selected_format=st.selectbox("Choose output format",list(formats),key=f"format_{doc['id']}")
        st.session_state.export_edit_buffers[doc_key]=json.loads(json.dumps(editable_value))
        edited_export_snapshot=_snapshot(editable_value)
        baseline_snapshot=st.session_state.last_saved_export_snapshot.get(doc_key,latest_snapshot)
        current_edit_detected=edited_export_snapshot!=baseline_snapshot
        export_edits_detected=current_edit_detected
        st.session_state.export_dirty_state[doc_key]=export_edits_detected
        st.session_state.export_dirty_docs[doc_key]=export_edits_detected
        selected_name=formats[selected_format]
        export_bundle=all_exports(extraction(db,doc["id"]))
        if selected_name=="api_payload.json":
            selected_data=json.dumps(editable_value, indent=2, ensure_ascii=False).encode("utf-8")
        else:
            selected_data=export_bundle[selected_name]

        st.markdown("#### Format preview")
        if selected_format=="JSON":
            st.json(editable_value)
        elif selected_format=="CSV":
            try:
                preview_df=pd.read_csv(io.StringIO(selected_data.decode("utf-8")))
                st.dataframe(preview_df, width="stretch", hide_index=True)
            except Exception:
                st.code(selected_data.decode("utf-8", errors="ignore"), language="csv")
        elif selected_format=="Excel":
            st.info("Excel preview shown as table from current extracted fields.")
            excel_preview_df=pd.DataFrame(
                [
                    {
                        "Field":k,
                        "Value":v.get("value",v) if isinstance(v,dict) else v,
                        "Source page":v.get("source_page","") if isinstance(v,dict) else "",
                    }
                    for k,v in editable_value.get("fields",{}).items()
                ]
            )
            st.dataframe(excel_preview_df, width="stretch", hide_index=True)
        elif selected_format=="API Payload":
            st.json(editable_value)
        elif selected_format=="ZIP":
            try:
                with zipfile.ZipFile(io.BytesIO(selected_data)) as archive:
                    st.dataframe(pd.DataFrame({"Files in ZIP":archive.namelist()}), width="stretch", hide_index=True)
            except Exception:
                st.info("ZIP generated and ready for download.")

        if export_edits_detected:
            action_left,action_right=st.columns(2)
            with action_left:
                if st.button("Save and export edits", width="stretch", key=f"save_export_edits_{doc['id']}"):
                    save_correction(db,doc["id"],editable_value)
                    saved_snapshot=_snapshot(editable_value)
                    st.session_state.last_saved_export_snapshot[doc_key]=saved_snapshot
                    st.session_state.saved_correction_snapshot[doc_key]=saved_snapshot
                    st.session_state.export_dirty_docs[doc_key]=False
                    st.session_state.export_dirty_state[doc_key]=False
                    st.session_state.export_saved_notice[doc_key]=True
                    st.rerun()
            with action_right:
                st.info("Save changes to enable Download and Outlook actions.")
        else:
            if st.session_state.export_saved_notice.get(doc_key):
                st.success("Export edits saved. Download and Outlook actions are now enabled with updated data.")
                st.session_state.export_saved_notice[doc_key]=False
            if selected_format=="ZIP":
                st.download_button(f"Download {selected_format}", selected_data, file_name=selected_name, width="stretch", key=f"download_{doc['id']}_{selected_format.lower()}")
            else:
                action_left,action_right=st.columns(2)
                with action_left:
                    st.download_button(f"Download {selected_format}", selected_data, file_name=selected_name, width="stretch", key=f"download_{doc['id']}_{selected_format.lower()}")
                with action_right:
                    if st.button("Send via Outlook", width="stretch", key=f"outlook_{doc['id']}_{selected_format.lower()}"):
                        webbrowser.open("https://outlook.office.com/mail/")
                        log_plugin(db,doc["id"],"outlook_web_open","success",{"format":selected_format})
                        st.rerun()

def _chat(settings,db):
    st.markdown("<div class='hero'><h1>Your document conversation</h1><p>Attach a document, analyze it, correct its data, export it, or simply ask a question.</p></div>",unsafe_allow_html=True)
    _upload(settings,db)
    doc=_document_picker(db)
    _analysis(settings,db,doc)
    for message in st.session_state.messages:
        with st.chat_message(message["role"]): st.markdown(message["content"])
    prompt=None if st.session_state.get("local_mode") else st.chat_input("Ask about your document…")
    if st.session_state.get("local_mode"):
        st.info("Chat is disabled in LOCAL mode. Turn LOCAL off to use chat.")
    if prompt:
        st.session_state.messages.append({"role":"user","content":prompt})
        if not doc: reply="Attach or select a PDF first."
        elif ((settings.model_provider or "openai").lower()=="openai" and not settings.openai_configured):
            reply="Your PDF is stored. Add OPENAI_API_KEY to .env and restart DocuMind for AI-powered answers."
        elif ((settings.model_provider or "openai").lower()=="gemini" and not settings.gemini_configured):
            reply="Your PDF is stored. Add GEMINI_API_KEY to .env and restart DocuMind for AI-powered answers."
        else:
            try: reply=answer(settings,[{"number":p["page_number"],"text":p["native_text"] or ""} for p in doc["pages"]],prompt)
            except IntelligenceError as exc: reply=str(exc)
        st.session_state.messages.append({"role":"assistant","content":reply}); st.rerun()
    batch_ids=st.session_state.batch_document_ids
    if len(batch_ids)>1:
        st.subheader("Document outputs")
        tabs=st.tabs([f"{get_document(db,document_id)['filename']} · {get_document(db,document_id).get('document_type') or 'Type pending'}" for document_id in batch_ids])
        for tab,document_id in zip(tabs,batch_ids):
            with tab:
                batch_doc=get_document(db,document_id)
                st.markdown(f"#### {batch_doc['filename']}")
                st.caption(f"Identified type: **{batch_doc.get('document_type') or 'Not identified yet'}** · {batch_doc['page_count']} pages · {batch_doc['processing_status']}")
                if batch_doc.get("processing_status") in ("complete","partial") and extraction(db,document_id):
                    _workspace(settings,db,batch_doc)
                else:
                    st.info("Analyze this batch to display this document's extraction.")
    else:
        _workspace(settings,db,doc)

def _library(db):
    st.markdown("<div class='hero'><h1>Document library</h1><p>Your stored files and their processing metadata.</p></div>",unsafe_allow_html=True)
    docs=_session_documents(db)
    if not docs: st.info("No documents stored yet. Add one from Chat."); return
    for d in docs:
        with st.container(border=True):
            a,b,c,dcol=st.columns([4,1,2,2])
            a.markdown(f"**{d['filename']}**"); b.write(f"{d['page_count']} pages"); c.write(d.get("document_type") or "Unclassified"); dcol.write(d["processing_status"])
            st.caption(f"Stored {d['created_at']} · {d.get('summary') or 'No summary yet'}")
            if st.button("Open in chat",key=f"open_{d['id']}"): st.session_state.document_id=d["id"]; st.session_state.view="Chat"; st.rerun()

def render_application(settings):
    _init(); _style(); _sidebar(settings)
    if st.session_state.view=="Library":
        _library(settings.database_path)
    else:
        _chat(settings,settings.database_path)
