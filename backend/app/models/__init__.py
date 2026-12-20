"""Every ORM model, imported so Alembic and the metadata see the whole schema."""

from app.database import Base
from app.models.knowledge import ArticleChunk, ArticleVersion, KnowledgeArticle
from app.models.ml import BiasAnalysis, ClassificationPrediction, ModelMetric, ModelRegistry, SemanticMatch
from app.models.ops import FailedJob, Notification, OutboxEvent, ReportJob
from app.models.tickets import (
    AgentSkill,
    CustomerFeedback,
    DuplicateTicket,
    Intent,
    Queue,
    Ticket,
    TicketAssignment,
    TicketAttachment,
    TicketEmbedding,
    TicketHistory,
    TicketMessage,
)
from app.models.users import (
    Agent,
    AuditLog,
    Customer,
    IdempotencyKey,
    NotificationPreference,
    Permission,
    RefreshToken,
    Role,
    RolePermission,
    User,
    UserRole,
)

__all__ = [
    "Agent", "AgentSkill", "ArticleChunk", "ArticleVersion", "AuditLog", "Base", "BiasAnalysis", "ClassificationPrediction",
    "Customer", "CustomerFeedback", "DuplicateTicket", "FailedJob", "IdempotencyKey", "Intent", "KnowledgeArticle",
    "ModelMetric", "ModelRegistry", "Notification", "NotificationPreference", "OutboxEvent", "Permission", "Queue",
    "RefreshToken", "ReportJob", "Role", "RolePermission", "SemanticMatch", "Ticket", "TicketAssignment",
    "TicketAttachment", "TicketEmbedding", "TicketHistory", "TicketMessage", "User", "UserRole",
]
