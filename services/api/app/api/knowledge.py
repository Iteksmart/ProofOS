from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import Article
from app.schemas.schemas import ArticleCreate, ArticleOut

router = APIRouter()


def _scope(user, org_id: int) -> None:
    if user.org_id != org_id:
        raise HTTPException(status_code=403, detail="org scope mismatch")


@router.get("", response_model=list[ArticleOut])
def list_articles(org_id: int, q: str | None = None, category: str | None = None, limit: int = Query(200, le=1000), db: Session = Depends(get_db), user=Depends(get_current_user)):
    _scope(user, org_id)
    query = db.query(Article).filter(Article.org_id == org_id)
    if category:
        query = query.filter(Article.category == category)
    if q:
        like = f"%{q}%"
        query = query.filter((Article.title.ilike(like)) | (Article.body.ilike(like)) | (Article.tags.ilike(like)))
    return query.order_by(Article.updated_at.desc()).limit(limit).all()


@router.post("", response_model=ArticleOut, status_code=201)
def create_article(payload: ArticleCreate, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _scope(user, payload.org_id)
    a = Article(org_id=payload.org_id, title=payload.title, body=payload.body, category=payload.category, tags=payload.tags, published=payload.published)
    db.add(a)
    db.commit()
    db.refresh(a)
    emit(db, "kb.article.created", {"id": a.id, "title": a.title}, actor_of(user), {"org_id": payload.org_id}, {"reason": "knowledge base"})
    return a


@router.patch("/{aid}", response_model=ArticleOut)
def update_article(aid: int, payload: dict, db: Session = Depends(get_db), user=Depends(get_current_user)):
    a = db.query(Article).filter(Article.id == aid).first()
    if not a:
        raise HTTPException(status_code=404, detail="article not found")
    _scope(user, a.org_id)
    for field in ("title", "body", "category", "tags", "published"):
        if field in payload:
            setattr(a, field, payload[field])
    db.commit()
    db.refresh(a)
    return a


# ---------------------------------------------------------------------------
# Ticket <-> knowledge linking and suggestions
# ---------------------------------------------------------------------------
import re as _re

from app.models.models import Ticket, TicketArticleLink

_STOP = {"the", "a", "an", "and", "or", "to", "of", "in", "on", "for", "is", "it", "not", "with", "my", "our", "at", "be",
         "can", "cannot", "this", "that", "from", "after", "when", "are", "was", "has", "have", "i", "we", "you"}


def _terms(text: str) -> set[str]:
    return {w for w in _re.findall(r"[a-z0-9][a-z0-9.\-]{1,}", (text or "").lower()) if w not in _STOP}


def _ticket(db: Session, user, tid: int) -> Ticket:
    t = db.query(Ticket).filter(Ticket.id == tid, Ticket.org_id == user.org_id).first()
    if not t:
        raise HTTPException(status_code=404, detail="ticket not found")
    return t


@router.get("/suggest")
def suggest(ticket_id: int, limit: int = Query(5, ge=1, le=20), db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Published articles ranked by overlap with the ticket's title (weighted) and body."""
    t = _ticket(db, user, ticket_id)
    title_terms, body_terms = _terms(t.title), _terms(t.body)
    linked = {l.article_id for l in db.query(TicketArticleLink).filter(TicketArticleLink.ticket_id == t.id).all()}
    ranked = []
    for a in db.query(Article).filter(Article.org_id == user.org_id, Article.published.is_(True)).all():
        doc = _terms(f"{a.title} {a.tags} {a.category}") | _terms(a.body)
        head = _terms(f"{a.title} {a.tags}")
        score = 3 * len(title_terms & head) + 2 * len(title_terms & doc) + len(body_terms & doc)
        if score:
            ranked.append({"id": a.id, "title": a.title, "category": a.category, "score": score, "linked": a.id in linked,
                           "matched": sorted((title_terms | body_terms) & doc)[:8]})
    ranked.sort(key=lambda r: -r["score"])
    return ranked[:limit]


@router.get("/tickets/{ticket_id}/links")
def ticket_links(ticket_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    t = _ticket(db, user, ticket_id)
    ids = [l.article_id for l in db.query(TicketArticleLink).filter(TicketArticleLink.ticket_id == t.id).all()]
    arts = db.query(Article).filter(Article.id.in_(ids)).all() if ids else []
    return [{"id": a.id, "title": a.title, "category": a.category} for a in arts]


@router.post("/tickets/{ticket_id}/links/{article_id}", status_code=201)
def link_article(ticket_id: int, article_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role in {"viewer", "auditor"}:
        raise HTTPException(status_code=403, detail="read-only role")
    t = _ticket(db, user, ticket_id)
    a = db.query(Article).filter(Article.id == article_id, Article.org_id == user.org_id).first()
    if not a:
        raise HTTPException(status_code=404, detail="article not found")
    if not db.query(TicketArticleLink).filter(TicketArticleLink.ticket_id == t.id, TicketArticleLink.article_id == a.id).first():
        db.add(TicketArticleLink(org_id=user.org_id, ticket_id=t.id, article_id=a.id))
        db.commit()
        emit(db, "ticket.article.linked", {"ticket_id": t.id, "article_id": a.id}, actor_of(user), {"org_id": user.org_id, "ticket_id": t.id},
             {"reason": "knowledge reuse"})
    return {"ticket_id": t.id, "article_id": a.id}


@router.delete("/tickets/{ticket_id}/links/{article_id}", status_code=204)
def unlink_article(ticket_id: int, article_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role in {"viewer", "auditor"}:
        raise HTTPException(status_code=403, detail="read-only role")
    t = _ticket(db, user, ticket_id)
    db.query(TicketArticleLink).filter(TicketArticleLink.ticket_id == t.id, TicketArticleLink.article_id == article_id).delete()
    db.commit()
