from fastapi import APIRouter

from app.api.v1.endpoints import (
    admin,
    admin_courses,
    auth,
    community_courses,
    fdp_learning,
    member,
)

api_router = APIRouter()
api_router.include_router(auth.router, prefix="/auth", tags=["Auth"])
api_router.include_router(admin.router, prefix="/admin", tags=["Admin"])
api_router.include_router(admin_courses.router, prefix="/admin/courses", tags=["Admin Courses"])
api_router.include_router(fdp_learning.router, prefix="/fdp-learning", tags=["FDP Learning"])
api_router.include_router(community_courses.router, prefix="/community-courses", tags=["Community Courses"])
api_router.include_router(member.router, prefix="/member", tags=["Member Dashboard"])
