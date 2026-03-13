import os
import re
import json
import tempfile
from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.responses import JSONResponse
from docling.document_converter import DocumentConverter
from docling_core.types.doc.document import DoclingDocument

app = FastAPI()


def extract_text_from_file(file_bytes: bytes, filename: str) -> str:
    """Extract text from PDF or DOCX using Docling"""
    
    with tempfile.NamedTemporaryFile(delete=False, suffix=get_file_extension(filename)) as tmp:
        tmp.write(file_bytes)
        tmp_path = tmp.name

    try:
        converter = DocumentConverter()
        result = converter.convert(tmp_path)
        document: DoclingDocument = result.document
        
        raw_text = document.export_to_markdown()
        raw_text = fix_column_continuity(raw_text)
        
        return raw_text.strip()[:5000]
        
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def get_file_extension(filename: str) -> str:
    ext = os.path.splitext(filename)[1]
    return ext if ext else ".pdf"


def fix_column_continuity(text: str) -> str:
    text = re.sub(r'(\w)-\s*\n\s*(\w)', r'\1\2', text)
    text = re.sub(r'(\w)\s*\n\s*([a-z])', r'\1 \2', text)
    text = re.sub(r'\n{4,}', '\n\n\n', text)
    return text


def extract_name(text: str, filename: str = "") -> str:
    """BRUTE FORCE: Extract first 2 capitalized words from CV"""
    
    # PRIORITY 1: Try filename first
    if filename:
        name_from_file = os.path.splitext(filename)[0]
        # Remove suffixes
        for suffix in ['_Resume', '_CV', '_resume', '_cv', 'Resume', 'CV']:
            name_from_file = name_from_file.replace(suffix, '')
        # Split camelCase: JohnDoe2024 → John Doe
        match = re.match(r'^([A-Z][a-z]+)([A-Z][a-z]+)', name_from_file)
        if match:
            return f"{match.group(1)} {match.group(2)}"
        # Split underscore: John_Doe → John Doe
        if '_' in name_from_file:
            parts = name_from_file.split('_')[:2]
            if len(parts) == 2 and len(parts[0]) > 1 and len(parts[1]) > 1:
                return f"{parts[0]} {parts[1]}"
    
    # PRIORITY 2: BRUTE FORCE - First 2 capitalized words from CV text
    # Get first 500 characters only
    header = text[:500]
    
    # Remove ALL markdown formatting
    cleaned = re.sub(r'\*\*|\*', '', header)      # Remove bold
    cleaned = re.sub(r'^#+\s*', '', cleaned, flags=re.MULTILINE)  # Remove headers
    cleaned = re.sub(r'__|_', '', cleaned)         # Remove underline
    cleaned = re.sub(r'\[|\]', '', cleaned)        # Remove links
    
    # Split into individual words
    words = cleaned.split()
    
    # Find first 2 valid name words
    name_words = []
    skip_words = [
        'PROFESSIONAL', 'PROFILE', 'CURRICULUM', 'VITAE', 'RESUME', 'CV',
        'CONTACT', 'INFORMATION', 'PERSONAL', 'DETAILS', 'SUMMARY', 'OBJECTIVE',
        'WORK', 'EXPERIENCE', 'EDUCATION', 'SKILLS', 'CERTIFICATIONS', 'NAME',
        'Professional', 'Profile', 'Curriculum', 'Vitae', 'Resume', 'Cv',
        'Contact', 'Information', 'Personal', 'Details', 'Summary', 'Objective',
        'Work', 'Experience', 'Education', 'Skills', 'Certifications', 'Name'
    ]
    
    for word in words:
        # Clean punctuation
        clean_word = re.sub(r'[^\w\-]', '', word)
        
        # Skip empty or too short
        if len(clean_word) < 2:
            continue
        
        # Skip known false positives
        if clean_word in skip_words:
            continue
        
        # Check if it looks like a name (starts with capital)
        if clean_word[0].isupper():
            # Accept: ALL CAPS (DENIS) or Capitalized (Denis)
            if clean_word.isupper() or (clean_word[0].isupper() and clean_word[1:].islower()):
                name_words.append(clean_word)
                
                # Got 2 words? Return immediately!
                if len(name_words) >= 2:
                    # Convert to proper case
                    name = ' '.join(name_words[:2])
                    return name.title()
    
    # PRIORITY 3: Absolute fallback - just first 2 words period
    if len(words) >= 2:
        word1 = re.sub(r'[^\w]', '', words[0])
        word2 = re.sub(r'[^\w]', '', words[1])
        if len(word1) > 1 and len(word2) > 1:
            return f"{word1} {word2}".title()
    
    return None


def extract_email(text: str) -> str:
    """Extract email using regex"""
    pattern = r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}'
    match = re.search(pattern, text)
    return match.group(0).lower() if match else None


def extract_phone(text: str) -> str:
    """Extract phone number using regex"""
    patterns = [
        r'\+?\d{1,3}[-.\s]?\(?\d{1,4}\)?[-.\s]?\d{1,4}[-.\s]?\d{1,9}',
        r'\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}',
        r'\d{2,4}[-.\s]?\d{2,4}[-.\s]?\d{2,4}',
    ]
    
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            phone = match.group(0)
            phone = re.sub(r'[^\d+]', '', phone)
            if len(phone) >= 10:
                return phone
    
    return None


@app.post("/extract")
async def extract(file: UploadFile = File(...)):
    """Extract name, email & phone using regex"""
    try:
        contents = await file.read()

        if not contents:
            raise HTTPException(status_code=400, detail="Empty file")

        # Step 1: Extract text
        extracted_text = extract_text_from_file(contents, file.filename)
        
        if not extracted_text or len(extracted_text.strip()) < 10:
            raise HTTPException(status_code=400, detail="No text could be extracted")

        # Step 2: Extract all fields
        full_name = extract_name(extracted_text, file.filename)
        email = extract_email(extracted_text)
        phone = extract_phone(extracted_text)
        
        # Split name into first/last
        first_name = None
        last_name = None
        if full_name:
            name_parts = full_name.split()
            first_name = name_parts[0] if name_parts else None
            last_name = ' '.join(name_parts[1:]) if len(name_parts) > 1 else None

        # DEBUG OUTPUT
        print(f"\n=== EXTRACTION RESULT ===")
        print(f"File: {file.filename}")
        print(f"Name: {full_name}")
        print(f"Email: {email}")
        print(f"Phone: {phone}")
        print(f"First 300 chars: {extracted_text[:300]}")
        print(f"=========================\n")

        return JSONResponse({
            "success": True,
            "fileName": file.filename,
            "fullName": full_name,
            "firstName": first_name,
            "lastName": last_name,
            "email": email,
            "phone": phone,
            "rawText": extracted_text[:2000],
            "method": "regex"
        })

    except HTTPException:
        raise
    except Exception as e:
        print(f"ERROR: {str(e)}")
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": str(e),
                "fileName": file.filename if 'file' in locals() else "unknown"
            }
        )


@app.get("/health")
async def health():
    return {"status": "healthy", "service": "cv-extractor"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)