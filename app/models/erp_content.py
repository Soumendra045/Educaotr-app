"""
Read-only SQLAlchemy mappings for corporate course content tables in the ERP MySQL DB.
Registered on `ErpBase` (separate from `Base`) so `Base.metadata.create_all` never
attempts to create these tables in the local Educator Community database.
"""

from sqlalchemy import Column, DateTime, Enum, Integer, String, Text

from app.db.session import ErpBase


class ErpCorporateAcademy(ErpBase):
    __tablename__ = "corporate_academy"

    academy_id = Column(Integer, primary_key=True, autoincrement=True)
    academy_name = Column(String(255))
    academy_brand = Column(String(255))
    is_status = Column(Enum("0", "1", "2"))


class ErpDomain(ErpBase):
    __tablename__ = "domains"

    domain_id = Column(Integer, primary_key=True, autoincrement=True)
    academy_id = Column(Integer)
    domain_name = Column(String(245))
    doc_link = Column(Text)
    reg_open = Column(Enum("0", "1"))
    is_status = Column(Enum("0", "1"))
    record_link = Column(Text)
    outcome_of_course = Column(Text)
    course_access_link = Column(String(250))
    domain_thumbnail = Column(String(500), nullable=True)
    domain_description = Column(Text, nullable=True)
    certificate_to_be_earned = Column(String(500), nullable=True)
    offerletter_description = Column(Text, nullable=True)
    category_tag = Column(String(255), nullable=True)


class ErpCourse(ErpBase):
    __tablename__ = "courses"

    course_id = Column(Integer, primary_key=True, index=True)
    course_name = Column(String(255))
    domain_id = Column(Integer)
    order_id = Column(Integer)
    is_active = Column(Enum("0", "1"))
    doc_url = Column(String(350))
    verify_name = Column(String(350))


class ErpAcademyWeek(ErpBase):
    __tablename__ = "academy_week"

    week_id = Column(Integer, primary_key=True, autoincrement=True)
    domain_id = Column(Integer, nullable=True)
    week_sequence_number = Column(Integer, nullable=True)
    week_subject = Column(String(255), nullable=True)
    is_active = Column(Enum("0", "1", "2"))


class ErpAcademyModule(ErpBase):
    __tablename__ = "academy_module"

    module_id = Column(Integer, primary_key=True, autoincrement=True)
    module_sequence_number = Column(Integer)
    domain_id = Column(Integer, nullable=True)
    module_subject = Column(String(255), nullable=True)
    week_id = Column(Integer, nullable=True)


class ErpStep(ErpBase):
    __tablename__ = "steps"

    step_id = Column(Integer, primary_key=True, autoincrement=True)
    week_id = Column(Integer, nullable=True)
    domain_id = Column(Integer, nullable=True)
    module_id = Column(Integer, nullable=True)
    steps_subject = Column(String(255), nullable=True)
    button_name = Column(String(255), nullable=True)
    isquiz = Column(Enum("0", "1"))
    quiz = Column(Text, nullable=True)
    steps_sequence_number = Column(Integer)
    process_document_filename = Column(String(255))
    description = Column(Text, nullable=True)
    is_assessment = Column(Enum("0", "1"))


class ErpMcqBank(ErpBase):
    __tablename__ = "mcq_bank"

    mcq_id = Column(Integer, primary_key=True, index=True)
    domain_id = Column(Integer)
    ques_name = Column(String(445))
    a = Column(String(245))
    b = Column(String(245))
    c = Column(String(245))
    d = Column(String(245))
    mcq_type = Column(Enum("1", "2"))
    mcq_ans = Column(String(45))
    is_active = Column(Enum("0", "1"))
    difficulty = Column(Enum("1", "2", "3"))
