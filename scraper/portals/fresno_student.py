# scraper/portals/fresno_student.py
# Fixed to work with existing system structure

from scraper.portals.base import PortalEngine
from scraper.portals import register_portal  # Import from existing __init__.py
from playwright.async_api import Page  # Use ASYNC not sync
from bs4 import BeautifulSoup
from typing import Dict, Any, List
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type
from utils.ratelimiter import global_limiter
from utils.captcha_guard import ensure_not_captcha, CaptchaError


@register_portal("fresno_student")  # Use existing registration system
class FresnoStudentPortal(PortalEngine):
    """Fresno USD Student Portal scraper"""

    LOGIN = "https://students.fresnou.org/Home/SignIn?ReturnUrl=%2f"

    def __init__(self, page: Page, student_id: str, password: str):
        # Match existing base.py constructor signature
        super().__init__(page, student_id, password)

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=4, max=10),
        retry=retry_if_exception_type(Exception)
    )
    async def login(self) -> None:  # Must be async, no parameters
        """Login to Fresno student portal"""
        # Start tracing like other portals
        await self.page.context.tracing.start(screenshots=True, snapshots=True)

        # Rate limiting using existing utils
        await global_limiter.acquire()

        await self.page.goto(self.LOGIN, wait_until="domcontentloaded")

        # Check for CAPTCHA using existing guard
        await ensure_not_captcha(self.page)

        # Fill credentials based on actual HTML inspection
        await self.page.fill("input#UserName", self.sid)  # id="UserName" name="UserName"
        await self.page.fill("input#Password", self.pw)  # id="Password" name="Password"

        # Tiny debounce to avoid timing issues
        await self.page.wait_for_timeout(200)

        # Submit form using the actual button
        await self.page.click("button[type='submit']")  # <button type="submit"> with "Log in" text

        # Wait for redirect to confirm success - Fresno redirects to Profile/Summary page
        await self.page.wait_for_url(lambda url: "Profile" in url and "Summary" in url, timeout=15_000)

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=4, max=10),
        retry=retry_if_exception_type(Exception)
    )
    async def fetch_grades(self) -> List[Dict[str, Any]]:  # Must return List[Dict], be async
        """Extract grades - returns List[Dict] to match base.py signature"""
        # Rate limiting
        await global_limiter.acquire()

        # Check for CAPTCHA
        await ensure_not_captcha(self.page)

        # Wait for content to load
        await self.page.wait_for_load_state("networkidle")

        # Get the content
        html_content = await self.page.content()

        parsed = self._parse_fresno_grades(html_content)

        # Return List[Dict] format to match existing base.py signature
        return parsed

    def _parse_fresno_grades(self, html: str) -> List[Dict[str, Any]]:
        """Parse Fresno-specific grade format from Summary page"""
        soup = BeautifulSoup(html, "html.parser")
        courses = []

        # Look for grade table rows
        for row in soup.select("tr[data-sectionid]"):  # Rows with data-sectionid attribute
            cells = row.find_all("td")

            if len(cells) >= 2:
                course_name = None
                teacher_name = None

                # Look through cells for course information
                for cell in cells:
                    cell_text = cell.get_text(strip=True)

                    # Skip empty cells
                    if not cell_text:
                        continue

                    # Check if this cell contains a course name (not teacher)
                    # Course names are usually shorter and don't have periods
                    if (not course_name and
                            cell_text and
                            len(cell_text) < 20 and  # Course names are usually short
                            "." not in cell_text and  # Teacher names have periods
                            not any(title in cell_text for title in ["Mr.", "Mrs.", "Ms.", "Dr."])):
                        course_name = cell_text

                    # Look for teacher name (has period in format like "T. Pottorff")
                    teacher_link = cell.find("a", {"data-connect-quickmessage": True})
                    if teacher_link and not teacher_name:
                        teacher_name = teacher_link.get_text(strip=True)

                # Look for grade badge
                grade_badge = row.find("span", class_="badge-grade")
                if grade_badge:
                    grade_text = grade_badge.get_text(strip=True)

                    # Get the detailed percentage from data attribute if available
                    detailed_grade = grade_badge.get("data-original-title", "")

                    # Extract percentage from detailed_info if available
                    percentage = None
                    if detailed_grade and "%" in detailed_grade:
                        try:
                            # Extract "73.10%" from "73.10% as of 6/6/2025"
                            percentage = float(detailed_grade.split("%")[0])
                        except (ValueError, IndexError):
                            pass

                    if grade_text and grade_text != "-":  # Only include courses with actual grades
                        # Use course name if found, otherwise fall back to data-sectionid or teacher
                        if not course_name:
                            # Try to get course info from the row's data-sectionid
                            section_id = row.get("data-sectionid", "")
                            course_name = f"Course {section_id}" if section_id else f"Course by {teacher_name}"

                        courses.append({
                            "course_name": course_name,
                            "teacher": teacher_name,
                            "grade": grade_text,
                            "percentage": percentage
                        })

        return courses

    def _extract_letter_grade(self, grade_text: str) -> str:
        """Extract letter grade from grade text"""
        grade_text = grade_text.strip()

        # Handle "A (92%)" format
        if "(" in grade_text:
            return grade_text.split("(")[0].strip()

        # Handle pure letter grades
        if grade_text in ["A", "B", "C", "D", "F", "A+", "A-", "B+", "B-", "C+", "C-", "D+", "D-"]:
            return grade_text

        return grade_text

    def _extract_percentage(self, grade_text: str) -> float:
        """Extract percentage from grade text if available"""
        if "(" in grade_text and "%" in grade_text:
            try:
                percentage_part = grade_text.split("(")[1].replace(")", "").replace("%", "")
                return float(percentage_part)
            except (ValueError, IndexError):
                pass

        elif "%" in grade_text and "(" not in grade_text:
            try:
                return float(grade_text.replace("%", "").strip())
            except ValueError:
                pass

        return None